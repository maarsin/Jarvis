# J.A.R.V.I.S. – český hlasový AI asistent pro Windows

Oslovíte ho **„Jarvisi, …“** a on česky odpoví hlasem. Postaveno krok po kroku s pomocí AI (Claude), bez předchozí znalosti programování.

## Co umí

- **Poslouchá na slovo** – rozpoznávání řeči běží v počítači (faster-whisper), odpovídá hlasem.
- **Hudba** z YouTube na povel, **hlasitost**, **okna a aplikace**.
- **Počasí**, kurz eura, **ranní briefing**, **připomínky**.
- **Pošta a kalendář** (klasický Outlook) – čtení, hledání, odpovědi; odeslání vždy potvrzuje uživatel.
- **Tabulky** – „připiš 50 do sloupce Výdaje“.
- **Vidí obrazovku**, čte články, diktování textu.
- **Okno HUD** s reaktorem, přepisem a widgety.
- Režimy **Gemini / Gemini Live** (zdarma s limity) a **GPT / GPT Live / GPT Live+** (placené OpenAI; Live+ = plný model s nejlidštějším hlasem).

Nebezpečné akce (odeslání e-mailu, mazání, zavírání aplikací) musí vždy potvrdit uživatel sám – AI je nemůže provést bez něj.

## Instalace

1. Stáhněte projekt: zelené tlačítko **Code → Download ZIP** a rozbalte ho.
2. Spusťte **`instalovat.bat`** (nainstaluje Python 3.12, je-li potřeba, a všechny balíčky).
3. Do souboru `.env` vložte zdarma klíč Gemini z [aistudio.google.com](https://aistudio.google.com).
4. Spusťte **`spustit.bat`** (nebo zástupce „Jarvis“ na ploše).

Podrobný návod pro začátečníky je v [NAVOD.txt](NAVOD.txt).

**Požadavky:** Windows 10/11, mikrofon, internet. Grafika NVIDIA je volitelná (rychlejší rozpoznávání řeči).

## Struktura

```
main.py            spouštěcí bod
config.yaml        nastavení (jméno, město, režimy, hlasy)
jarvis/brains/     napojení na AI (Gemini, OpenAI, Ollama, Claude)
jarvis/voice/      rozpoznávání řeči a hlas
jarvis/tools/      nástroje (pošta, hudba, okna, počasí…) – nový nástroj = funkce s @tool
jarvis/hud.py      okno HUD
```

## Soukromí

API klíče zůstávají jen v souboru `.env` ve vašem počítači (není v repozitáři). Hlas a texty se posílají ke zpracování Googlu (Gemini), případně OpenAI. Jde o hobby projekt bez bezpečnostního auditu – používáte na vlastní riziko.
