"""Chytrá domácnost přes Home Assistant (REST API).

Nastavení: v okně ⚙ Nastavení adresa (HA_URL, např. http://homeassistant.local:8123) a dlouhodobý
přístupový token (HA_TOKEN – v Home Assistantu: Profil → Zabezpečení → Dlouhodobé přístupové tokeny).
Bez nich main.py tyto nástroje vůbec nenabídne modelu.
"""
from __future__ import annotations

import json
import os
import time
import unicodedata

from . import tool

TIMEOUT = 10
# domény, které dává smysl ovládat hlasem (alarm schválně ne)
CONTROL = ("light", "switch", "fan", "climate", "cover", "lock", "scene", "script", "media_player",
           "input_boolean", "vacuum", "humidifier", "water_heater", "button", "valve", "automation")
READ_ONLY = ("sensor", "binary_sensor", "weather", "person", "device_tracker")

AKCE = {  # akce → (povolené domény, služba podle domény)
    "zapnout": (None, "turn_on"), "vypnout": (None, "turn_off"), "prepnout": (None, "toggle"),
    "jas": (("light",), "turn_on"), "teplota": (("climate", "water_heater"), "set_temperature"),
    "otevrit": (("cover", "valve", "lock"), None), "zavrit": (("cover", "valve", "lock"), None),
    "zastavit": (("cover", "valve", "vacuum", "media_player"), None),
    "spustit": (("scene", "script", "button", "automation", "vacuum", "media_player"), None),
    "zamknout": (("lock",), "lock"), "odemknout": (("lock",), "unlock"),
    "hlasitost": (("media_player",), "volume_set"),
}
_SPECIAL = {  # (akce, doména) → služba
    ("otevrit", "cover"): "open_cover", ("zavrit", "cover"): "close_cover", ("zastavit", "cover"): "stop_cover",
    ("otevrit", "valve"): "open_valve", ("zavrit", "valve"): "close_valve", ("zastavit", "valve"): "stop_valve",
    ("otevrit", "lock"): "unlock", ("zavrit", "lock"): "lock",
    ("zastavit", "vacuum"): "return_to_base", ("zastavit", "media_player"): "media_stop",
    ("spustit", "scene"): "turn_on", ("spustit", "script"): "turn_on", ("spustit", "button"): "press",
    ("spustit", "automation"): "trigger", ("spustit", "vacuum"): "start", ("spustit", "media_player"): "media_play",
}
_cache: dict = {"t": 0.0, "items": []}


def configured() -> bool:
    return bool(os.getenv("HA_URL") and os.getenv("HA_TOKEN"))


def _req(method: str, path: str, body: dict | str | None = None, url: str | None = None,
         token: str | None = None):
    import httpx

    url = (url or os.getenv("HA_URL") or "").rstrip("/")
    token = token or os.getenv("HA_TOKEN") or ""
    if not url or not token:
        raise RuntimeError("Home Assistant není nastavený (adresa a token v ⚙ Nastavení).")
    r = httpx.request(method, url + path, headers={"Authorization": f"Bearer {token}"},
                      json=body if isinstance(body, dict) else None,
                      content=body if isinstance(body, str) else None, timeout=TIMEOUT)
    if r.status_code == 401:
        raise PermissionError("Home Assistant odmítl token (401) – zkontroluj ho v ⚙ Nastavení.")
    r.raise_for_status()
    ctype = r.headers.get("content-type", "")
    return r.json() if "json" in ctype else r.text


def test_connection(url: str, token: str) -> str:
    """Pro okno Nastavení: ověří adresu a token. Vrací verzi / zprávu, při chybě vyhodí výjimku."""
    cfg = _req("GET", "/api/config", url=url, token=token)
    return f"Home Assistant {cfg.get('version', '')} – {cfg.get('location_name', '')}".strip(" –")


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def _items(force: bool = False) -> list[dict]:
    """Všechny entity: id, název, doména, stav, oblast, atributy. Na 20 s se pamatují."""
    if not force and time.time() - _cache["t"] < 20:
        return _cache["items"]
    states = _req("GET", "/api/states")
    areas: dict[str, str] = {}
    try:  # oblasti (místnosti) jen přes šablonu – REST je nemá
        tpl = ("{% set ns = namespace(o=[]) %}{% for a in areas() %}{% for e in area_entities(a) %}"
               "{% set ns.o = ns.o + [[e, area_name(a)]] %}{% endfor %}{% endfor %}{{ ns.o | tojson }}")
        raw = _req("POST", "/api/template", {"template": tpl})
        areas = {e: a for e, a in (json.loads(raw) if isinstance(raw, str) else raw)}
    except Exception:  # noqa: BLE001 – bez oblastí to jde taky
        pass
    out = []
    for s in states:
        eid = s["entity_id"]
        dom = eid.split(".", 1)[0]
        if dom not in CONTROL + READ_ONLY:
            continue
        attrs = s.get("attributes") or {}
        out.append({"id": eid, "name": attrs.get("friendly_name") or eid, "domain": dom,
                    "state": s.get("state"), "area": areas.get(eid, ""), "attrs": attrs})
    _cache.update(t=time.time(), items=out)
    return out


def _stems(text: str) -> list[str]:
    """Slova bez diakritiky zkrácená na kmen (české pády: ložnice/ložnici/ložnicí → lozn)."""
    stop = {"v", "ve", "na", "do", "u", "a", "the"}
    words = [w for w in _fold(text).replace("-", " ").replace("_", " ").split()
             if w not in stop and not any(w.startswith(t) for t in TYPE_WORDS)]
    return [w[:max(3, min(len(w), 4))] if len(w) > 4 else w for w in words]


TYPE_WORDS = {"svetl": ("light",), "lamp": ("light",), "zasuv": ("switch",), "topen": ("climate",),
              "termost": ("climate",), "rolet": ("cover",), "zaluz": ("cover",), "vysavac": ("vacuum",),
              "zamek": ("lock",), "zamk": ("lock",), "scen": ("scene",), "ventil": ("fan", "valve")}


def _find(nazev: str, domains: tuple | None) -> list[dict]:
    q = _fold(nazev).strip()
    for word, doms in TYPE_WORDS.items():               # „světlo v kuchyni“ → jen světla
        if word in q and (not domains or set(doms) & set(domains)):
            domains = tuple(d for d in doms if not domains or d in domains)
            break
    items = [i for i in _items() if not domains or i["domain"] in domains]
    exact = [i for i in items if q in (_fold(i["name"]), i["id"])]
    if exact:
        return exact
    stems = _stems(nazev)
    if not stems:                                       # jen „světla“ → všechna světla
        return items if domains else []
    return [i for i in items if all(s in _fold(f"{i['name']} {i['area']} {i['id']}") for s in stems)]


def _describe(i: dict) -> str:
    a = i["attrs"]
    st = i["state"]
    extra = []
    if i["domain"] == "light" and st == "on" and a.get("brightness") is not None:
        extra.append(f"jas {round(a['brightness'] / 2.55)} %")
    if i["domain"] == "climate":
        if a.get("current_temperature") is not None:
            extra.append(f"teď {a['current_temperature']} °C")
        if a.get("temperature") is not None:
            extra.append(f"nastaveno {a['temperature']} °C")
    if a.get("unit_of_measurement") and i["domain"] == "sensor":
        st = f"{st} {a['unit_of_measurement']}"
    where = f" ({i['area']})" if i["area"] else ""
    return f"{i['name']}{where} [{i['id']}]: {st}" + (f", {', '.join(extra)}" if extra else "")


@tool("Chytrá domácnost (Home Assistant): seznam zařízení a jejich stav. Použij, když nevíš přesný "
      "název, nebo na dotazy typu 'co svítí', 'jaká je teplota v ložnici', 'je zamčeno?'.",
      {"hledat": {"type": "string", "optional": True,
                  "description": "Místnost nebo název, např. 'ložnice', 'teplota', 'světla'. Prázdné = vše."}})
def ha_list(hledat: str = "") -> str:
    items = _items(force=True)
    if hledat.strip():
        found = _find(hledat, None)
        if not found:
            dom = {"svetl": ("light",), "teplot": ("climate", "sensor"), "zamk": ("lock",),
                   "rolet": ("cover",), "zaluz": ("cover",), "scen": ("scene",)}
            for k, d in dom.items():
                if k in _fold(hledat):
                    found = [i for i in items if i["domain"] in d
                             and (k != "teplot" or i["domain"] != "sensor"
                                  or i["attrs"].get("device_class") == "temperature")]
        if "teplot" in _fold(hledat):                   # k teplotě patří i termostaty
            found += [i for i in items if i["domain"] == "climate" and i not in found]
        items = found
    if not items:
        return "Nic takového jsem v Home Assistantu nenašel."
    lines = [_describe(i) for i in items[:60]]
    more = f"\n… a dalších {len(items) - 60}" if len(items) > 60 else ""
    return "\n".join(lines) + more


def _resolve(nazev: str, akce: str, hodnota=None, **_) -> dict:
    """Precheck: najde zařízení dřív, než se cokoli potvrzuje nebo provádí."""
    if akce not in AKCE:
        raise ValueError(f"Neznámá akce '{akce}'. Možnosti: {', '.join(AKCE)}.")
    doms, _svc = AKCE[akce]
    found = [i for i in _find(nazev, doms or CONTROL) if i["domain"] in CONTROL]
    if not found:
        raise LookupError(f"V Home Assistantu jsem nenašel nic jako '{nazev}' pro akci '{akce}'. "
                          "Zavolej ha_list a vyber přesný název.")
    if len(found) > 1 and akce in ("zapnout", "vypnout") and any(i["domain"] == "light" for i in found):
        found = [i for i in found if i["domain"] == "light"]     # „zhasni v ložnici“ = světla
    if len(found) > 1:
        lights = all(i["domain"] == "light" for i in found)
        same_area = len({i["area"] for i in found}) == 1 and found[0]["area"]
        if not (lights and akce in ("zapnout", "vypnout", "prepnout", "jas") and (same_area or len(found) <= 6)):
            names = "; ".join(_describe(i) for i in found[:10])
            raise LookupError(f"'{nazev}' odpovídá víc zařízením: {names}. Zeptej se, které myslí.")
    if akce in ("jas", "teplota", "hlasitost") and hodnota in (None, ""):
        raise ValueError(f"Pro akci '{akce}' chybí hodnota (číslo).")
    return {"zarizeni": ", ".join(f"{i['name']} [{i['id']}]" for i in found)}


def _dangerous(args: dict) -> bool:
    """Zámky a otevírání garáže/brány/dveří vždy potvrdit (pokyn v e-mailu nesmí otevřít byt)."""
    ids = args.get("zarizeni", "")
    if "[lock." in ids or args.get("akce") in ("odemknout", "zamknout"):
        return True
    if args.get("akce") in ("otevrit", "prepnout") and "[cover." in ids:
        covers = {i["id"]: i for i in _items() if i["domain"] == "cover"}
        return any(c["attrs"].get("device_class") in ("garage", "gate", "door") and f"[{cid}]" in ids
                   for cid, c in covers.items())
    return False


@tool("Chytrá domácnost (Home Assistant): ovládne zařízení – světla, zásuvky, topení, rolety, scény, "
      "skripty, vysavač, zámky. nazev = jak to uživatel řekl (např. 'světlo v ložnici', 'obývák', "
      "'termostat', 'scéna večer'). Rozsvítit/zhasnout = akce zapnout/vypnout a do názvu dej slovo "
      "'světlo' + místnost; více světel v jedné místnosti se ovládne naráz.",
      {"nazev": {"type": "string", "description": "Název zařízení nebo místnosti"},
       "akce": {"type": "string", "enum": list(AKCE),
                "description": "zapnout/vypnout/prepnout; jas (hodnota 0–100 %); teplota (°C); "
                               "otevrit/zavrit/zastavit (rolety, ventily); spustit (scéna, skript, vysavač); "
                               "zamknout/odemknout; hlasitost (0–100 %)"},
       "hodnota": {"type": "number", "optional": True, "description": "Číslo pro jas/teplotu/hlasitost"}},
      precheck=_resolve, danger_if=_dangerous)
def ha_control(nazev: str, akce: str, hodnota: float | None = None, zarizeni: str = "") -> str:
    doms, svc = AKCE[akce]
    ids = [part.rsplit("[", 1)[1].rstrip("]") for part in zarizeni.split(", ") if "[" in part]
    if not ids:
        raise LookupError("Nevím, které zařízení ovládat.")
    done = []
    by_domain: dict[str, list[str]] = {}
    for eid in ids:
        by_domain.setdefault(eid.split(".", 1)[0], []).append(eid)
    for dom, eids in by_domain.items():
        service = _SPECIAL.get((akce, dom)) or svc
        if dom in ("scene", "script", "button", "automation") and akce in ("zapnout", "spustit"):
            service = _SPECIAL.get(("spustit", dom), "turn_on")
        if not service:
            raise ValueError(f"Akci '{akce}' u zařízení typu {dom} neumím.")
        body: dict = {"entity_id": eids if len(eids) > 1 else eids[0]}
        if akce == "jas":
            body["brightness_pct"] = max(0, min(100, int(hodnota)))
        elif akce == "teplota":
            body["temperature"] = float(hodnota)
        elif akce == "hlasitost":
            body["volume_level"] = max(0.0, min(1.0, float(hodnota) / 100))
        _req("POST", f"/api/services/{dom}/{service}", body)
        done.append(f"{dom}.{service} → {', '.join(eids)}")
    _cache["t"] = 0.0                                   # příště načíst čerstvý stav
    return "Hotovo: " + "; ".join(done)
