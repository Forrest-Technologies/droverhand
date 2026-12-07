# A bot's own voice

The Voice section of the bot editor, captured on 2026-12-04 in Chromium with `scripts/check-native-browser.mjs` in its
live mode, reduced motion, against a Release server on a throwaway PostgreSQL with the Release browser publish. The
speech models come from a stand-in endpoint connected as a compatible endpoint. Every name and model is a sample.

`<scene>-<width>-<theme>.png`, at 1280 and 360 px, dark and light:

| Scene | State |
| --- | --- |
| bot-voice-own | Sample writer reads aloud with its own model and voice; live calls follow the space |
| bot-voice-space | Sample researcher follows the space's voice for both |
| bot-voice-loading | The space's voice choices held unanswered |
| bot-voice-failed | The space's voice choices answered 503 |
| bot-voice-empty | No model of the space is marked for speech |
