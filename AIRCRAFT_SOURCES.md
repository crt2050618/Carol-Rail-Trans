# 西部航班机号核对

航班号、始发地、目的地、服务日期及实际起降时间来自已保存的[中国南方航空](https://www.csair.com/cn/status/)或[西藏航空](https://www.tibetairlines.com.cn/stdair/homepage)到达记录。只有具备独立落地记录且缺少机型的航段才会触发查询。经停前后逐段核实，不能用另一段、上一次或计划中的飞机代替。未确认的记录继续显示为待核。

同次查询如覆盖同一呼号的其他航段，可以为已有机型的 Trip.com 历史记录和南航实飞回执补全机号。要求对应航段的日期、起降时刻、机场及原机型全部相符，保留原记录。南航回执保留航司机型和实际起降时间，机号另标观测来源。此项核对不扩大日期范围，不增加请求次数。补全机号与新增机型分别计数。

部分机号通过 [Asemanjoo (asemanjoo.ir)](https://asemanjoo.ir/en/data/license) 的历史观测核对。其观测数据包括来自 [adsb.lol](https://www.adsb.lol/) 和 [Airplanes.live](https://airplanes.live/) 的数据（[ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)）以及 [adsb.fi](https://adsb.fi/)。机型还需与 tar1090 本地机队索引和适用的机型勘误相符。

## 核对结果与归属

公开的机号匹配结果采用 [Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/)。在本仓库的 [每日文件](cloud_data/flights/) 中，按 `registration_source == "asemanjoo"` 可提取这部分结果。观测依据见相应的 `evidence_url`，航司记录见 `movement_source`。这项许可只涉及由上述开放观测衍生的匹配结果。程序、航司原始资料及其他独立数据各保留其原有权利和使用条件。

## 自动运行范围

`western_identity.py` 用[公开接口](https://asemanjoo.ir/en/data/api)按单个民航呼号和已有缺口日期核对。每轮至多请求一次，设置每日限额、同一呼号冷却和异常退避。没有待核航段时不发请求。只使用观测时间区间进行计算，不保存接口原始响应，不从该接口引入航线、商业航班号、时刻表、延误或轨迹数据。航司和雷达的正常采集不依赖这个补充接口。

每天按北京时间最多核对 72 次。先给跨夜到达和旧缺口留出 36 次。另 36 次从 09:24 至 23:24 每 24 分钟开放一次，未用额度当天保留。前半段每 6 次、后半段每 3 次优先核对一次近期到达。此限制只适用于机号补查，不影响航司起降回执和雷达采集。

志愿接收网络可能有盲区和延迟。遵守[服务条款](https://asemanjoo.ir/en/terms)，仅供非商业研究参考，不用于航空导航、运行或出行决策。实际航班情况请以航司和机场为准。
