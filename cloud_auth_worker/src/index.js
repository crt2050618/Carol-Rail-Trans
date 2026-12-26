/**
 * AeroPattern 0-Cost Cloud Auth + Encrypted Shared API Key Vault + AI Proxy
 * Runs on Cloudflare Workers + D1 (Free tier: 100k req/day, never sleeps).
 *
 * Required Wrangler Secrets (never committed to Git):
 *   npx wrangler secret put JWT_SECRET
 *   npx wrangler secret put VAULT_SECRET
 */

import {syncLibrary} from "./library.js";

const PASSWORD_RE = /^(?=.*[A-Za-z])(?=.*\d).{8,15}$/;
const TOKEN_TTL_SECONDS = 60 * 60 * 24 * 30; // 30 days

function corsHeaders(request) {
  const origin = request.headers.get("Origin") || "*";
  return {
    "Access-Control-Allow-Origin": origin,
    "Access-Control-Allow-Methods": "GET, POST, PUT, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
    "Access-Control-Max-Age": "86400",
    Vary: "Origin",
  };
}

function jsonResp(request, data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      ...corsHeaders(request),
    },
  });
}

// ==================== Crypto Helpers (Native Web Crypto, 0 deps) ====================

function bytesToB64(bytes) {
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}

function b64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function b64UrlEncode(strOrBytes) {
  const bytes = typeof strOrBytes === "string" ? new TextEncoder().encode(strOrBytes) : strOrBytes;
  return bytesToB64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function b64UrlDecodeToStr(b64url) {
  let b64 = b64url.replace(/-/g, "+").replace(/_/g, "/");
  while (b64.length % 4) b64 += "=";
  return new TextDecoder().decode(b64ToBytes(b64));
}

async function hashPassword(password, saltBytes) {
  const keyMat = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(password),
    "PBKDF2",
    false,
    ["deriveBits"]
  );
  const bits = await crypto.subtle.deriveBits(
    { name: "PBKDF2", salt: saltBytes, iterations: 100000, hash: "SHA-256" },
    keyMat,
    256
  );
  return bytesToB64(new Uint8Array(bits));
}

function timingSafeEqual(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

async function signJwt(payload, secret) {
  const header = b64UrlEncode(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const body = b64UrlEncode(JSON.stringify(payload));
  const data = `${header}.${body}`;
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const sig = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(data));
  return `${data}.${b64UrlEncode(new Uint8Array(sig))}`;
}

async function verifyJwt(token, secret) {
  const parts = (token || "").split(".");
  if (parts.length !== 3) return null;
  const [header, body, sig] = parts;
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const expectedSig = b64UrlEncode(
    new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(`${header}.${body}`)))
  );
  if (!timingSafeEqual(sig, expectedSig)) return null;
  try {
    const payload = JSON.parse(b64UrlDecodeToStr(body));
    if (payload.exp && Math.floor(Date.now() / 1000) > payload.exp) return null;
    return payload;
  } catch {
    return null;
  }
}

async function getVaultAesKey(vaultSecret) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(vaultSecret));
  return crypto.subtle.importKey("raw", digest, { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
}

async function encryptVault(obj, vaultSecret) {
  const key = await getVaultAesKey(vaultSecret);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const plain = new TextEncoder().encode(JSON.stringify(obj));
  const cipher = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, plain);
  return {
    encrypted_payload: bytesToB64(new Uint8Array(cipher)),
    iv: bytesToB64(iv),
  };
}

async function decryptVault(encryptedPayload, ivB64, vaultSecret) {
  const key = await getVaultAesKey(vaultSecret);
  const plain = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: b64ToBytes(ivB64) },
    key,
    b64ToBytes(encryptedPayload)
  );
  return JSON.parse(new TextDecoder().decode(plain));
}

function maskSecret(s) {
  const str = (s || "").trim();
  if (!str) return "";
  if (str.length <= 8) return "*".repeat(str.length);
  return `${str.slice(0, 4)}********${str.slice(-4)}`;
}

function defaultVault() {
  return {
    active_provider: "deepseek",
    enable_fallback: true,
    providers: {
      deepseek: { api_key: "", base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
      qwen: { api_key: "", base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", model: "qwen-plus" },
      gemini: { api_key: "", base_url: "https://generativelanguage.googleapis.com/v1beta", model: "gemini-3.5-flash" },
    },
  };
}

function publicVault(vault) {
  const out = {
    active_provider: vault.active_provider || "deepseek",
    enable_fallback: vault.enable_fallback !== false,
    providers: {},
  };
  for (const pid of ["deepseek", "qwen", "gemini"]) {
    const p = vault.providers?.[pid] || {};
    const raw = (p.api_key || "").trim();
    out.providers[pid] = {
      has_key: Boolean(raw),
      api_key_masked: maskSecret(raw),
      base_url: p.base_url || defaultVault().providers[pid].base_url,
      model: p.model || defaultVault().providers[pid].model,
    };
  }
  return out;
}

// ==================== Validation ====================

function validateCredentials(username, password) {
  const u = (username || "").trim();
  if (!u || u.length > 32) {
    return "用户名长度需为 1–32 个字符（中英文/数字均可）";
  }
  if (!PASSWORD_RE.test(password || "")) {
    return "密码必须为 8–15 位，且至少包含 1 个英文字母和 1 个数字";
  }
  return null;
}

async function authenticate(request, env) {
  const auth = request.headers.get("Authorization") || "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  if (!token) return null;
  return verifyJwt(token, env.JWT_SECRET);
}

async function loadUserVault(env, userId) {
  const row = await env.DB.prepare("SELECT encrypted_payload, iv FROM user_vault WHERE user_id = ?")
    .bind(userId)
    .first();
  if (!row) return defaultVault();
  try {
    return await decryptVault(row.encrypted_payload, row.iv, env.VAULT_SECRET);
  } catch {
    return defaultVault();
  }
}

// ==================== AI Proxy Helper (Solves Mobile Browser CORS!) ====================

async function callProviderAI(pid, pcfg, messages) {
  const key = (pcfg.api_key || "").trim();
  if (!key) throw new Error(`${pid} 未配置 API Key`);
  const baseUrl = (pcfg.base_url || "").replace(/\/+$/, "");
  const model = (pcfg.model || "").trim();

  if (pid === "gemini") {
    const sys = messages.filter((m) => m.role === "system").map((m) => m.content).join("\n\n");
    const contents = messages
      .filter((m) => m.role !== "system")
      .map((m) => ({ role: m.role === "assistant" ? "model" : "user", parts: [{ text: m.content }] }));
    const payload = { contents, generationConfig: { temperature: 0.4, maxOutputTokens: 1600 } };
    if (sys) payload.systemInstruction = { parts: [{ text: sys }] };
    const resp = await fetch(`${baseUrl}/models/${encodeURIComponent(model)}:generateContent?key=${encodeURIComponent(key)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error?.message || `HTTP ${resp.status}`);
    const text = (data.candidates?.[0]?.content?.parts || []).map((p) => p.text || "").join("").trim();
    if (!text) throw new Error("Gemini 返回为空");
    return text;
  }

  const resp = await fetch(`${baseUrl}/chat/completions`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
    body: JSON.stringify({ model, messages, temperature: 0.4, max_tokens: 1600 }),
  });
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error?.message || `HTTP ${resp.status}`);
  const text = (data.choices?.[0]?.message?.content || "").trim();
  if (!text) throw new Error(`${pid} 返回为空`);
  return text;
}

// ==================== Main Router ====================

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: corsHeaders(request) });
    }

    const url = new URL(request.url);
    const path = url.pathname;

    // Anonymous, fixed upstream. Never forward client headers or access the vault.
    const photo = path.match(/^\/api\/aircraft\/([A-Z0-9]{1,4}-?[A-Z0-9]{2,6})\/photo$/);
    if (photo && request.method === "GET") {
      try {
        const response = await fetch("https://api.planespotters.net/pub/photos/reg/" + photo[1], {
          headers: {"User-Agent": "AeroPattern/1.0 (+https://github.com/crt2050618/Carol-Rail-Trans)"},
          redirect: "manual", signal: AbortSignal.timeout(6000),
        });
        if (response.ok) return jsonResp(request, await response.json());
        return jsonResp(request, { photos: [], upstream: response.status }, 502);
      } catch (err) {
        return jsonResp(request, { photos: [], upstream: err.name }, 502);
      }
    }

    if (path === "/health" || path === "/") {
      return jsonResp(request, { ok: true, service: "AeroPattern Cloud Auth & Shared Vault" });
    }

    if (!env.JWT_SECRET || !env.VAULT_SECRET) {
      return jsonResp(request, { ok: false, error: "服务端尚未配置 JWT_SECRET / VAULT_SECRET 密钥" }, 500);
    }

    try {
      // 1. Register
      if (path === "/api/auth/register" && request.method === "POST") {
        const body = await request.json();
        const username = (body.username || "").trim();
        const password = String(body.password || "");
        const err = validateCredentials(username, password);
        if (err) return jsonResp(request, { ok: false, error: err }, 400);

        const lower = username.toLowerCase();
        const existing = await env.DB.prepare("SELECT id FROM users WHERE username_lower = ?").bind(lower).first();
        if (existing) {
          return jsonResp(request, { ok: false, error: "该用户名已被占用，请换一个名称" }, 409);
        }

        const salt = crypto.getRandomValues(new Uint8Array(16));
        const pwHash = await hashPassword(password, salt);
        const now = new Date().toISOString();

        const ins = await env.DB.prepare(
          "INSERT INTO users (username, username_lower, password_salt, password_hash, created_at, last_login_at) VALUES (?, ?, ?, ?, ?, ?)"
        )
          .bind(username, lower, bytesToB64(salt), pwHash, now, now)
          .run();

        const userId = ins.meta.last_row_id;
        const exp = Math.floor(Date.now() / 1000) + TOKEN_TTL_SECONDS;
        const token = await signJwt({ sub: userId, username, exp }, env.JWT_SECRET);

        return jsonResp(request, {
          ok: true,
          token,
          user: { id: userId, username },
          vault: publicVault(defaultVault()),
        });
      }

      // 2. Login
      if (path === "/api/auth/login" && request.method === "POST") {
        const body = await request.json();
        const username = (body.username || "").trim();
        const password = String(body.password || "");
        if (!username || !password) {
          return jsonResp(request, { ok: false, error: "请输入用户名和密码" }, 400);
        }

        const user = await env.DB.prepare(
          "SELECT id, username, password_salt, password_hash FROM users WHERE username_lower = ?"
        )
          .bind(username.toLowerCase())
          .first();

        if (!user) {
          return jsonResp(request, { ok: false, error: "用户名或密码错误" }, 401);
        }

        const computed = await hashPassword(password, b64ToBytes(user.password_salt));
        if (!timingSafeEqual(computed, user.password_hash)) {
          return jsonResp(request, { ok: false, error: "用户名或密码错误" }, 401);
        }

        await env.DB.prepare("UPDATE users SET last_login_at = ? WHERE id = ?")
          .bind(new Date().toISOString(), user.id)
          .run();

        const exp = Math.floor(Date.now() / 1000) + TOKEN_TTL_SECONDS;
        const token = await signJwt({ sub: user.id, username: user.username, exp }, env.JWT_SECRET);
        const vault = await loadUserVault(env, user.id);

        return jsonResp(request, {
          ok: true,
          token,
          user: { id: user.id, username: user.username },
          vault: publicVault(vault),
        });
      }

      // Authenticated routes below
      const claims = await authenticate(request, env);
      if (!claims) {
        return jsonResp(request, { ok: false, error: "登录已过期或未登录，请重新登录" }, 401);
      }

      if (path === "/api/library" && request.method === "POST") {
        const reply = (data, status) => {
          const response = jsonResp(request, data, status);
          response.headers.set("Cache-Control", "private, no-store");
          return response;
        };
        try {
          return await syncLibrary(request, env, claims.sub, encryptVault, decryptVault, reply);
        } catch (error) {
          return reply({ok:false}, error instanceof SyntaxError ? 400 : 503);
        }
      }

      // 3. Get current user & masked vault (or full vault for PC local backend sync when ?include_secrets=1)
      if (path === "/api/auth/me" && request.method === "GET") {
        const vault = await loadUserVault(env, claims.sub);
        const includeSecrets = url.searchParams.get("include_secrets") === "1";
        return jsonResp(request, {
          ok: true,
          user: { id: claims.sub, username: claims.username },
          vault: includeSecrets ? vault : publicVault(vault),
        });
      }

      // 4. Update shared API key vault
      if (path === "/api/vault" && request.method === "PUT") {
        const body = await request.json();
        const current = await loadUserVault(env, claims.sub);
        const merged = {
          active_provider: body.active_provider || current.active_provider || "deepseek",
          enable_fallback: body.enable_fallback !== undefined ? Boolean(body.enable_fallback) : current.enable_fallback !== false,
          providers: { ...defaultVault().providers, ...(current.providers || {}) },
        };

        if (body.providers && typeof body.providers === "object") {
          for (const pid of ["deepseek", "qwen", "gemini"]) {
            const incoming = body.providers[pid];
            if (!incoming || typeof incoming !== "object") continue;
            const prev = merged.providers[pid] || defaultVault().providers[pid];
            const nextKey = incoming.clear_key
              ? ""
              : (incoming.api_key || "").trim()
              ? incoming.api_key.trim()
              : prev.api_key || "";
            merged.providers[pid] = {
              api_key: nextKey,
              base_url: (incoming.base_url || prev.base_url || "").trim(),
              model: (incoming.model || prev.model || "").trim(),
            };
          }
        }

        const enc = await encryptVault(merged, env.VAULT_SECRET);
        const now = new Date().toISOString();
        await env.DB.prepare(
          `INSERT INTO user_vault (user_id, encrypted_payload, iv, updated_at)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
             encrypted_payload = excluded.encrypted_payload,
             iv = excluded.iv,
             updated_at = excluded.updated_at`
        )
          .bind(claims.sub, enc.encrypted_payload, enc.iv, now)
          .run();

        return jsonResp(request, { ok: true, vault: publicVault(merged), updated_at: now });
      }

      // 5. Authenticated AI Proxy (lets Phone GitHub Pages use shared keys securely without CORS issues!)
      if (path === "/api/ai/proxy" && request.method === "POST") {
        const body = await request.json();
        const messages = Array.isArray(body.messages) ? body.messages : [];
        if (!messages.length) return jsonResp(request, { ok: false, error: "messages 不能为空" }, 400);

        const vault = await loadUserVault(env, claims.sub);
        const primary = body.provider || vault.active_provider || "deepseek";
        const order = [primary];
        if (vault.enable_fallback !== false) {
          for (const p of ["deepseek", "qwen", "gemini"]) {
            if (!order.includes(p)) order.push(p);
          }
        }
        const configured = order.filter((p) => (vault.providers?.[p]?.api_key || "").trim());
        if (!configured.length) {
          return jsonResp(request, { ok: false, error: "当前账号尚未保存任何大模型 API Key，请先在设置中填写" }, 400);
        }

        const errors = [];
        for (const pid of configured) {
          const t0 = Date.now();
          try {
            const content = await callProviderAI(pid, vault.providers[pid], messages);
            return jsonResp(request, {
              ok: true,
              provider: pid,
              model: vault.providers[pid].model,
              latency_ms: Date.now() - t0,
              content,
            });
          } catch (e) {
            errors.push(`${pid}: ${e.message}`);
          }
        }
        return jsonResp(request, { ok: false, error: `所有已配置模型调用失败：${errors.join("；")}` }, 502);
      }

      return jsonResp(request, { ok: false, error: "Not Found" }, 404);
    } catch (e) {
      return jsonResp(request, { ok: false, error: `服务端错误：${e.message}` }, 500);
    }
  },
};
