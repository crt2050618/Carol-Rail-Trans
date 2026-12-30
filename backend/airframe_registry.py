"""Registration-specific aircraft references shared by offline and hosted clients.

FAA public aircraft registry, 2026-12-30. Match N-number and Mode S hex,
then cross-check the model and series with the December Part 121 table.
https://www.faa.gov/licenses_certificates/aircraft_certification/aircraft_registry/releasable_aircraft_download/
Only the named commercial aircraft are listed. No operator or owner records.
"""

FAA_121 = ("https://www.faa.gov/sites/faa.gov/files/2026-12/"
           "NAARMO_US_Commercial_RVSM_Approvals_Part_121_Section_3.pdf#page=")

# Only resolve a conflicting type when the reported type is also an exact match.
# N8713M has conflicting registry and operational labels and is intentionally absent.
# The Part 121 table uses E170 for the whole family. Its 200 series is E175.
# For the specific tails below verify the long wing separately on the airframe page.
# LR and LL alone do not identify the wing.
US_CORRECTIONS = {
    ("N17272", "A12403", "B37M"): ("B38M", FAA_121 + "217"),
    ("N8773Q", "AC1327", "B738"): ("B38M", FAA_121 + "199"),
    ("N8934Q", "AC536C", "B738"): ("B38M", FAA_121 + "204"),
    ("N8984L", "AC65FB", "B738"): ("B38M", FAA_121 + "206"),
    ("N37536", "A4493E", "B38M"): ("B39M", FAA_121 + "232"),
    ("N864GT", "ABDE5B", "B743"): ("B748", FAA_121 + "57"),
    ("N247FE", "A24A82", "B762"): ("B763", FAA_121 + "112"),
    ("N249FE", "A251F0", "B762"): ("B763", FAA_121 + "112"),
    ("N254FE", "A266DC", "B762"): ("B763", FAA_121 + "112"),
    ("N342DU", "A3C51A", "A333"): ("BCS3", FAA_121 + "70"),
    ("N320BK", "A36E73", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n320bk"),
    ("N324ES", "A37DA1", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n324es"),
    ("N325DM", "A3813A", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n325dm"),
    ("N326CJ", "A384D5", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n326cj"),
    ("N327PG", "A3899D", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n327pg"),
    ("N330JT", "A396A9", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n330jt"),
    ("N331SC", "A39B19", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n331sc"),
    ("N336TS", "A3ADD3", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n336ts"),
    ("N344JA", "A3CCF3", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n344ja"),
    ("N406SY", "A4C492", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n406sy"),
    ("N626SY", "A82E2E", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n626sy"),
    ("N627SY", "A831E5", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n627sy"),
    ("N634SY", "A84E3F", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n634sy"),
    ("N775YX", "AA7DD6", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n775yx"),
    ("N776YX", "AA818D", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n776yx"),
    ("N778YX", "AA88FB", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n778yx"),
    ("N782YX", "AA9A30", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n782yx"),
    ("N787YX", "AAACC3", "E170"): ("E75L", "https://www.flightradar24.com/data/aircraft/n787yx"),
    ("N347JT", "A3D829", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n347jt"),
    ("N348RA", "A3DC7E", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n348ra"),
    ("N349DD", "A3DF0C", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n349dd"),
    ("N351SC", "A3EA17", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n351sc"),
    ("N352KR", "A3ED2C", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n352kr"),
    ("N354CG", "A3F3E2", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n354cg"),
    ("N359MH", "A40757", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n359mh"),
    ("N360YF", "A40E78", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n360yf"),
    ("N536SY", "A6C85E", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n536sy"),
    ("N639SY", "A860D2", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n639sy"),
    ("N640SY", "A866E2", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n640sy"),
    ("N642SY", "A86E50", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n642sy"),
    ("N643SY", "A87207", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n643sy"),
    ("N670QX", "A8DD2C", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n670qx"),
    ("N672QX", "A8E49A", "E195"): ("E75L", "https://www.flightradar24.com/data/aircraft/n672qx"),
    ("N395DC", "A495AA", "D328"): ("J328", FAA_121 + "145"),
    ("N398DC", "A4A0CF", "D328"): ("J328", FAA_121 + "145"),
}

# A registration can narrow an existing type for display only. Keep the common
# ICAO code for aggregation. Uncertain conversions and variant-free rows use
# the family label. CL-600-2C11 is the CRJ550, not identifiable by airline alone.
# https://tc.canada.ca/en/aviation/commercial-air-services/operational-evaluation-reports/crj-series
# https://www.boeing.com/content/dam/boeing/v2/airports/acaps/737MAX_RevK.pdf
LABELS_SINCE = "2026-12-20"
REGISTERED_MODELS = {
    "B190": {
        "Beechcraft 1900C": """
            N101UE N103SF N110AX N113AX N114AX N118AX N124AX N124GP N125AX N126AX N150KJ N153GA
            N154GA N172GA N194GA N198GA N218SL N241AX N246AX N248AX N422AX N575F N640AX N64UC
            N719GL
        """.split(),
        "Beechcraft 1900D": """
            N100UX N132KC N184UX N195GL N201GL N220GL N231YV N240GL N245GL N247GL N261GL N474LC
            N542AX N60MJ
        """.split(),
    },
    "B38M": {
        "737-8-200": """
            N810MG N811NV N812NV N813NV N814NV N815NV N816NV N817NV N818NV N819NV N820NV N821NV
            N822NV N823NV N824NV N825NV N826NV N827NV N828NV N829NV N832NV
        """.split(),
    },
    "C208": {
        "Cessna 208B": """
            N190BA N215BA N241BA N248BA N31SA N404BA N4118K N490SA N495SA N522SA N535SA N610BA
            N616BA N619MA N750Z N772BA N803F N823MA N867BA N881SA N903DP N952BA
        """.split(),
    },
    "C402": {
        "Cessna 402C": """
            N160PB N247GS N2611X N2651S N267CA N290CA N3292M N375R N402HG N406GA N409BK N4630N
            N466CA N494BC N524CA N57PB N663AA N6765T N68752 N6875D N706CA N747WS N903CA
        """.split(),
    },
    "CRJ7": {
        "CRJ-550": """
            N374CA N503GJ N506GJ N508GJ N509GJ N511GJ N516GJ N519GJ N520GJ N521GJ N522GJ N523GJ
            N524GJ N526GJ N529GJ N530GJ N531GJ N532GJ N533GJ N534GJ N535GJ N536GJ N537GJ N538GJ
            N540GJ N542GJ N543GJ N544GJ N545GJ N546GJ N547GJ N548GJ N549GJ N551GJ N552GJ N553GJ
            N554GJ N556GJ N557GJ N558GJ N559GJ N561GJ N562GJ N563GJ N564GJ N565GJ N566GJ N568GJ
            N569GJ N570GJ N571GJ N572GJ N573GJ N574GJ N575GJ N576GJ N578GJ N579GJ N603SK N607SK
            N656CA N658CA N682SK N685SK N689SK N691SK N707EV N708EV N709EV N710EV N712EV N712SK
            N713EV N716EV N717EV N718EV N719EV N723EV N738EV N738SK N743SK N751EV N753EV N758EV
            N759EV N762SK N767SK N771SK N778SK N780SK N782SK N783SK N784SK N785SK N786SK N787SK
            N788SK N789SK N790SK N791SK N792SK N793SK N794SK N795SK N796SK N797SK
        """.split(),
    },
}
