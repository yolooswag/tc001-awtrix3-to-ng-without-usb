"""Port AWTRIX 3 HA automations to AWTRIX NG. Dry run by default; --apply to write.

Run AFTER the clock runs NG with mqttPrefix set to PREFIX and MQTT enabled.
Usage: HA_URL=http://ha:8123 HA_USER=me AWTRIX_PREFIX=awtrix_xxxxxx python -I ha_migrate_ng.py <password-file> [--apply]
The automation ids below are the author's: edit CRYPTO/SPOTIFY/CLEAR/OFF_ID/TEMPO to yours (an example, not generic).
"""
import copy, json, os, sys, urllib.parse, urllib.request

BASE = os.environ.get("HA_URL", "http://homeassistant.local:8123")
HA_USER = os.environ.get("HA_USER", "admin")
CID = BASE + "/"
PREFIX = os.environ.get("AWTRIX_PREFIX", "awtrix_xxxxxx")  # must equal mqttPrefix on the NG clock
BACKUP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backup")

CRYPTO, SPOTIFY, CLEAR = "1717187040887", "1717360440055", "1717365871680"
OFF_ID = "1737661783040"
TEMPO = ["1730237913899", "1737160762837", "1737160874589",
         "1737162908513", "1737163088183", "1737163140134"]
DISABLE = ["automation.awtrix_random_effect", "automation.awtrix_weather_forecast_service_calls"]
DEAD_APPS = ("jeef_weather", "jeef_weather_sun", "effect")  # no NG equivalent

def call(method, path, data=None, form=False, tok=None):
    h, body = {}, None
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            h["Content-Type"] = "application/json"
    if tok:
        h["Authorization"] = "Bearer " + tok
    raw = urllib.request.urlopen(urllib.request.Request(BASE + path, body, h, method=method)).read()
    return json.loads(raw) if raw else None

def rep(s, old, new):
    assert old in s, "pattern missing: " + old
    return s.replace(old, new)

def to_topic(t):
    return t.replace(PREFIX + "/custom/", PREFIX + "/cmd/apps/pushed/")

def fix_crypto(c):
    c["actions"] = [a for a in c["actions"] if not a["data"]["topic"].endswith("/custom")]  # app order is set once, not every 3 min
    for a in c["actions"]:
        a["data"]["topic"] = to_topic(a["data"]["topic"])
        a["data"]["payload"] = rep(a["data"]["payload"], '"duration": 7', '"durationMs": 7000')

def fix_spotify(c):
    for ch in c["actions"][0]["choose"]:
        d = ch["sequence"][0]["data"]
        d["topic"] = to_topic(d["topic"])
        if "payload" in d:
            p = d["payload"]
            p = rep(p, '"rainbow": true,', '"textColor": "palette",\n  "palette": "Rainbow",')
            p = rep(p, '  "pushIcon": 0,\n', "")
            p = rep(p, '  "textCase": 0,\n', "")
            p = rep(p, '"textOffset"', '"textOffsetX"')
            p = rep(p, '"progressC": "18B04C"', '"progressColor": "#18B04C"')
            d["payload"] = p

def fix_clear(c):
    c["action"] = [a for a in c["action"] if not a["data"]["topic"].endswith(DEAD_APPS)]
    for a in c["action"]:
        a["data"]["topic"] = to_topic(a["data"]["topic"])

def fix_tempo(c):
    for a in c["actions"]:
        n = a["target"]["entity_id"].rsplit("_", 1)[1]
        r, g, b = a["data"]["rgb_color"]
        a.clear()
        a.update({"action": "mqtt.publish", "metadata": {}, "data": {
            "topic": f"{PREFIX}/cmd/indicators/{n}",
            "payload": json.dumps({"color": "#%02X%02X%02X" % (r, g, b)}),
            "qos": 0, "retain": False}})

def fix_off(c):
    c["actions"] = [{"action": "mqtt.publish", "metadata": {}, "data": {
        "topic": f"{PREFIX}/cmd/indicators/{n}", "payload": "{}", "qos": 0, "retain": False}}
        for n in (1, 2, 3)]

JOBS = [(CRYPTO, fix_crypto), (SPOTIFY, fix_spotify), (CLEAR, fix_clear), (OFF_ID, fix_off)] + \
       [(i, fix_tempo) for i in TEMPO]

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    apply = "--apply" in sys.argv
    pw = open(sys.argv[1], encoding="utf-8").read().strip()
    f = call("POST", "/auth/login_flow", {"client_id": CID, "handler": ["homeassistant", None], "redirect_uri": CID})
    r = call("POST", "/auth/login_flow/" + f["flow_id"], {"client_id": CID, "username": HA_USER, "password": pw})
    assert r.get("type") == "create_entry", r
    tok = call("POST", "/auth/token", {"grant_type": "authorization_code", "code": r["result"], "client_id": CID}, form=True)["access_token"]
    os.makedirs(BACKUP, exist_ok=True)
    for i, fn in JOBS:
        c = call("GET", "/api/config/automation/config/" + i, tok=tok)
        json.dump(c, open(os.path.join(BACKUP, i + ".json"), "w", encoding="utf-8"), indent=1)
        n = copy.deepcopy(c)
        fn(n)
        print("=====", c["alias"], "(applied)" if apply else "(dry run)")
        print(json.dumps(n, indent=1, ensure_ascii=False)[:1800])
        if apply:
            call("POST", "/api/config/automation/config/" + i, n, tok=tok)
    if apply:
        for e in DISABLE:
            call("POST", "/api/services/automation/turn_off", {"entity_id": e}, tok=tok)
        print("disabled:", DISABLE)
