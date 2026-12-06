---
name: nakupni-pruzkum
description: Hledání a porovnání zboží v českých e-shopech (ceny, nejlevnější, nejlepší poměr cena/výkon, doporučení produktu). Použij vždy, když uživatel chce najít, porovnat nebo vybrat produkt ke koupi.
---

# Nákupní průzkum (Česko)

## Kde hledat
1. **Heureka.cz** nebo **Zbozi.cz** – rychlý přehled cen.
2. Ověř v obchodech: **Alza.cz, Datart.cz, CZC.cz, Mall.cz, Electroworld.cz** (u hudebnin i Thomann.cz, Muziker.cz).
3. Ceny uváděj v **Kč** včetně DPH.

## Postup
1. Najdi 3–6 vhodných produktů podle zadání (cena, typ, použití).
2. **Každý odkaz musí vést přímo na detail produktu** (ne kategorie, výpis, vyhledávání).
3. Každou stránku produktu **otevři (WebFetch)** a ověř:
   - název odpovídá,
   - aktuální cenu,
   - dostupnost (skladem / vyprodáno – zmiň, když je vyprodáno).
4. Z té stránky vezmi **obrázek** produktu (`og:image` nebo hlavní fotka).
5. Neověřený odkaz do výsledku **nedávej**.

## Více produktů najednou
Když uživatel chce víc různých věcí (např. mikrofon + sluchátka + stojan), spusť pro každou
kategorii **pomocného agenta paralelně** a výsledky spoj.

## Výsledek
- Krátké shrnutí česky (max. 5 vět): nejlevnější, nejlepší poměr cena/výkon, doporučení.
- Na konec řádek `---ODKAZY---` a JSON pole:

```
[{"nazev": "Trust GXT 232 Mantis", "url": "https://www.alza.cz/...", "obrazek": "https://...", "cena": "499 Kč"}]
```
