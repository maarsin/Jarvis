"""Kolik zbývá kreditu na OpenAI."""
from __future__ import annotations

from . import tool

CFG: dict = {}   # main.py nastaví config


@tool("Zjistí útratu za OpenAI (dnes a od zadaného data) a odhad, kolik zbývá kreditu v dolarech.")
def openai_credit() -> dict:
    from .. import billing

    return billing.summary(CFG)
