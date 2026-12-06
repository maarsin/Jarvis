"""Registr nástrojů.

Nový nástroj = funkce s dekorátorem @tool v libovolném souboru v této složce.
Soubory začínající "_" se nenačítají automaticky.
"""
from __future__ import annotations

import importlib
import json
import pkgutil
from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: Callable[..., Any]
    dangerous: bool = False
    precheck: Callable[..., Any] | None = None   # kontrola PŘED potvrzením (např. existuje adresát?)
    danger_if: Callable[[dict], bool] | None = None   # nebezpečné jen s některými údaji (např. Enter)


TOOLS: dict[str, Tool] = {}

# Funkce, která se zeptá uživatele na potvrzení. Nastavuje ji rozhraní
# (terminál / HUD). Model ji nemůže obejít.
ConfirmFn = Callable[[str, dict], bool]


def tool(description: str, parameters: dict | None = None, dangerous: bool = False,
         precheck: Callable[..., Any] | None = None, danger_if: Callable[[dict], bool] | None = None):
    """Dekorátor pro registraci nástroje. `parameters` = JSON schema vlastností.
    `precheck(**args)` se spustí před potvrzením; výjimka = nástroj selže a uživatel nic nepotvrzuje."""
    def deco(func):
        props = parameters or {}
        schema = {
            "type": "object",
            "properties": props,
            "required": [k for k, v in props.items() if not v.pop("optional", False)],
        }
        TOOLS[func.__name__] = Tool(func.__name__, description, schema, func, dangerous, precheck, danger_if)
        return func
    return deco


def load_all() -> None:
    for mod in pkgutil.iter_modules(__path__):
        if not mod.name.startswith("_"):
            importlib.import_module(f"{__name__}.{mod.name}")


def schemas(flavor: str = "chat") -> list[dict]:
    """Schémata pro modely. flavor='chat' (Chat Completions) nebo 'realtime' (plochý formát)."""
    out = []
    for t in TOOLS.values():
        if flavor == "realtime":
            out.append({"type": "function", "name": t.name,
                        "description": t.description, "parameters": t.parameters})
        else:
            out.append({"type": "function", "function": {
                "name": t.name, "description": t.description, "parameters": t.parameters}})
    return out


def execute(name: str, args: dict, confirm: ConfirmFn) -> str:
    """Spustí nástroj a vrátí JSON se stavem done / failed / cancelled."""
    t = TOOLS.get(name)
    if t is None:
        return json.dumps({"status": "failed", "error": f"Neznámý nástroj {name}"}, ensure_ascii=False)
    # Pojistka: chybějící / prázdné povinné údaje → nespouštět a neobtěžovat uživatele potvrzováním
    missing = [k for k in t.parameters.get("required", [])
               if k not in args or (isinstance(args[k], str) and not args[k].strip())]
    if missing:
        return json.dumps({"status": "failed",
                           "error": f"Chybí povinné údaje: {', '.join(missing)}. Nic jsem neudělal."},
                          ensure_ascii=False)
    if t.precheck:
        try:
            upd = t.precheck(**args)
            if isinstance(upd, dict):           # precheck může údaje upřesnit (jméno → adresa)
                args = {**args, **upd}
        except Exception as e:  # noqa: BLE001
            return json.dumps({"status": "failed", "error": f"{e} Nic jsem neudělal ani se neptal na potvrzení."},
                              ensure_ascii=False)
    if t.dangerous or (t.danger_if and t.danger_if(args)):
        answer = confirm(name, args)            # True = ano, False = uživatel řekl NE, None = nerozuměl
        if answer is False:
            return json.dumps({"status": "cancelled", "error":
                               "Uživatel řekl NE – s návrhem nesouhlasí (třeba je špatně text nebo adresát). "
                               "Neposílej to znovu stejně: zeptej se, co má změnit."}, ensure_ascii=False)
        if answer is not True:
            return json.dumps({"status": "cancelled", "error":
                               "Odpověď na potvrzení nebyla slyšet. Zeptej se, jestli to má udělat."},
                              ensure_ascii=False)
    try:
        result = t.func(**args)
        return json.dumps({"status": "done", "result": result}, ensure_ascii=False, default=str)
    except Exception as e:  # noqa: BLE001 – chybu vracíme modelu
        return json.dumps({"status": "failed", "error": f"{type(e).__name__}: {e}"}, ensure_ascii=False)
