# 14 · Neuro-vokaalit (`finnish_svs`), suomen prosodia ja selkeä laulu

> *Miksi suomenkielinen neuro-laulu kuulostaa yhtenä hetkenä kristallinkirkkaalta ja koskettavalta, ja toisena hetkenä hieman "humalaiselta", puuroutuneelta tai puristetulta?*

Tämä opas perustuu **26 kontrolloidun A/B-testin korvakuunteluun** Super Studion paikallisella **`finnish_svs_v3`**- ja **`finnish_svs_flow_expr_v2`**-mallilla sekä *Vanha laulu* -kappaleen aitojen ottojen vertailuun. Lisäksi opas kokoaa suomen prosodian ja laulun sovittamisen perussäännöt.

---

## 1. Kuusi syytä, miksi neuro-laulu puuroutuu (ja tarkat kynnysarvot)

A/B-mittaukset paljastivat kuusi konkreettista rajaa — nämä kaikki tarkistetaan nyt myös automaattisesti **ennen GPU-renderöintiä** Phrase Editorin oikean laidan **`Finnish Lyrics & Guard`** -palkissa (`core/vocal_clarity.py`):

| # | Tekijä | Missä hajoaa (korvakuunneltu raja) | Kristallinkirkas *Sweet Spot* |
|---|---|---|---|
| **1** | **Rekisteri × Timbre-referenssi** | Ilman timbre-referenssiä (`None`) tai Baritone-äänellä yli **`F4–G4` (`MIDI > 65`)** → puristettu falsetti, `l/s/v`-konsonantit sulavat puuroksi (*Vanha laulu* `D4–F5` ennen korjausta). | Pidä melodia äänen luonnollisella alueella (taulukko alla) TAI valitse rekisteriä vastaava äänireferenssi (`fi_soprano_clear.flac` korkeille!). |
| **2** | **Tavunopeus (`ms/tavu`)** | Alle **`145 ms/tavu`** (`> 6.9 tavua/s`, esim. 1/16 @ 160 BPM) → täyttä siansaksaa (`"kimätulikuketta"`), koska foneemille jää vain ~3 mel-ruutua! `145–210 ms/tavu` on kiireinen. | **`250–900 ms/tavu`** (`1.1–4.0 tavua/s`). Myös hitaat balladit (`1000–1500 ms/tavu`) soivat puhtaina (`oct = 0.989`). |
| **3** | **Tavuvuoto (`OVERFLOW`)** | Yksikin ylimääräinen tavu yli nuottimäärän pakkautuu **viimeiselle nuotille** → lauseen loppu muuttuu känniseksi sössötykseksi. | Tasan **1 tavu = 1 nuotti** (tai varovainen melisma `nuotteja >= tavuja`). |
| **4** | **`expression_mode`** | **`flow`** tuplaa sävelkorkeuden mediaanivirheen (`7.3c → 13.9c`) ja lisää heilahtelevia aluke-liukuja nopeissa/korkeissa kohdissa (*"humalainen" fiilis*). *(Super Studio `auto` käyttää nyt automaattisesti `humanize = 0.35`, ja `flow` vaimentaa nopeita nuotteja!)* | **`auto` / `humanize` (`humanize = 0.35`, `vibrato = 10c`, `portamento = 0.03s`)** = selkeä artikulaatio + luonnollinen elävyys. Kirurgiseen tarkkuuteen `strict` (`humanize = 0`). |
| **5** | **Fraasin pituus & tyhjä häntä** | Yli **`14 s`** fraasit tai yli **`2.5 s`** tyhjä hiljaisuus lopussa → mallin RoPE-ikkuna (`448 ruutua ≈ 5.2 s`) nosti hiljaisuuden kohinaa **`+10 dB`**. *(Super Studio trimmaa tyhjän hännän ja pilkkoo nyt pitkät fraasit automaattisesti hengitystauoista `<= 10.5 s` paloihin!)* | Pidä fraaseissa silti selkeitä hengitystaukoja (`>= 0.25 s`) säkeiden välissä, niin automaattinen pilkonta ja fraseeraus toimivat täydellisesti. |
| **6** | **`guidance_scale`, `steps` & v3-timbre** | `guidance_scale > 3.2` (referenssiäänen kanssa) tekee `s`-äänteistä metallisia; `vocal_breathiness > 0.55` hautaa konsonantit miksaukseen. *(Huom: ilman timbre-referenssiä `CFG` lukittuu aina `1.0`:aan!)* | **`CFG = 2.0–2.5`**, **`steps = 20–24`**, **`vocal_effort = 0.65–0.75`**, **`vocal_breathiness = 0.10–0.20`**. |

---

## 2. Ääniprofiilien luonnolliset *Sweet Spot* -rekisterit

Sama melodia (`"Kylmä tuuli kulkee metsän taa"`) testattuna eri rekistereillä ja äänireferensseillä (`models/voices/`):

| Ääniprofiili | Esimerkkireferenssi (`models/voices/`) | Paras selkeysalue | Milloin varoitus laukeaa |
|---|---|---|---|
| **Oletus (`ref=None`)** | *(tyhjä)* | **`C3 – F4`** (`MIDI 48–65`) | `> F4` muuttuu ohueksi/puristetuksi |
| **Basso** | `fi_bass_folk.flac`, `human_bass_it.wav` | **`G2 – C4`** (`MIDI 43–60`) | `> C4` menettää pohjan, `< F2` murenee |
| **Baritoni / Mies** | `fi_baritone_pop.flac`, `henri_vocal*.wav` | **`C3 – E4`** (`MIDI 48–64`) | `> E4` puristaa falsettiin (*Vanha laulu*!) |
| **Tenori** | `fi_tenor_rock.flac`, `human_tenor_de.wav` | **`E3 – G4`** (`MIDI 52–67`) | `> G4` vaatii avoimia vokaaleja |
| **Altto / Mezzo** | `fi_alto_pop.flac`, `fi_female_ballad.flac` | **`G3 – B4`** (`MIDI 55–71`) | Yläpäässä `> B4` konsonantit pehmenevät |
| **Sopraano** | `fi_soprano_clear.flac`, `human_soprano_de.wav` | **`C4 – E5`** (`MIDI 60–76`) | Yli **`C5`** (`> 523 Hz`) kirjoita yksinkertaisia avovokaaleja (`aa/oo/uu`), vältä tiheitä konsonanttiyhtymiä! |

> **Fysiikkaniksi yli `A4`/`C5`-huippuäänille:** Kun perustaajuus nousee yli 440–523 Hz:n, yläsävelsarjan portaat harvenevat niin paljon, että jopa oikea oopperasopraano avaa vokaalit (`i/y/u → a/o`). Jos kappaleessa on korkea kliimaksi, kirjoita huippuäänelle pitkä avoin vokaali (`"taa"`, `"maa"`, `"yö"`) äläkä konsonanttisumaa (`"myrskytuulten"`).

---

## 3. Luotettavat reseptit Super Studioon (kopioi Voice Editoriin)

### Resepti A: Kirkas, luonnollinen päälaulu (suositus yleiskäyttöön)
- **Malli:** `finnish_svs_v3`
- **Timbre-referenssi:** rekisteriä vastaava (`fi_baritone_pop.flac` / `fi_alto_pop.flac` / `fi_soprano_clear.flac`)
- **Expression:** `humanize`, **`humanize = 0.35`**, **`vibrato_depth_cents = 10`**, **`portamento_sec = 0.03`**
- **Sampling:** **`steps = 22`**, **`guidance_scale = 2.2`**
- **v3 Timbre:** **`vocal_effort = 0.68`**, **`vocal_breathiness = 0.15`**

### Resepti B: Kirurginen rytmilaulu / taustaharmonia
- Sama kuin A, mutta **`expression_mode = strict`** (`humanize = 0.0`, `vibrato = 0`). Nolla huojuntaa, täydellinen ajoitus.

### Resepti C: Läheinen, kuiskaava balladi (vähäeleiseen taustaan)
- **`vocal_effort = 0.35`**, **`vocal_breathiness = 0.45–0.55`** (älä nosta yli `0.65` jos taustalla on rumpuja/kitaroita — muuten konsonantit katoavat miksiin).
- **Kesto:** hitaat nuotit (`450–900 ms/tavu`) ja selkeät `0.5–1.0` iskun hengitystauot säkeiden välissä.

---

## 4. Suomenkielinen prosodia — miten teksti laulaa luontevasti

Neuro-malli noudattaa suomen foneemikestoja tarkasti, mutta säveltäjän kirjoittama rytmi ratkaisee, tuntuuko laulu aidolta suomelta:

1. **Pääpaino on AINA sanan 1. tavulla:**
   - Laita monisyllabisen sanan ensimmäinen tavu **vahvalle iskulle** (tahdin 1. tai 3. isku, `6/8`:ssa isku 1 tai 4).
   - *Huono:* `"yö-hön | KA-to-aa"` (jos `"to"` osuu vahvalle iskulle → kuulostaa vieraskieliseltä).
   - *Hyvä:* `"| KA-to-aa | YÖ-hön"`.
2. **Kunnioita pitkää ja lyhyttä vokaalia (kvantiteetti):**
   - Pitkä vokaali (`tuu-li`, `kul-kee`, `taa`, `ää-ni`) tai diftongi (`kau-nis`, `tie`) kestää luonnostaan **1.5–2× pidemmän nuotin** kuin lyhyt avotavu (`mä`, `ja`, `se`).
   - Jos laitat sanan `"kulkee"` niin että `"kul"` on puolinuotti ja `"kee"` on kahdeksasosa, laulu kuulostaa luonnottomalta. Käännä se toisin päin (`kul` 1/8 → `kee` 1/4 tai 1/2)!
3. **Geminaatat (`kk`, `pp`, `tt`, `ll`, `ss`):**
   - Kaksoiskonsonantti vaatii n. `145–165 ms` sulkuaikaa. Anna geminaattasanoille (`"pikkuhiljaa"`, `"hiljaisuus"`, `"syttyy"`) vähintään **`280–350 ms/tavu`** jotta kaksoiskonsonantti erottuu terävästi.
4. **Hengitystauot (`0.5` iskua neuro-laululle, `1.0–2.0` iskua ihmislaulajalle!):**
   - Vaikka `word_boundary_clarity` lisää pieniä `65–105 ms` sanaraja-alukkeita, aito **`0.5` iskun tauko** (pilkun tai säkeenlopun kohdalla) parantaa neuro-laulun sävelpuhtautta (`oct 0.962 → 0.983`).
   - **Jos biisiä laulaa myös oikea ihminen** (esim. *Guide-Vocal Shadowing* -äänityksessä), `0.5` iskua (`~0.3 s`) on kuitenkin liian lyhyt mukavaan sisäänhengitykseen, kun taas yli `3` iskun tyhjä tauko tuntuu helposti oudolta. Tähtää säkeiden väliin **`1.0 – 2.0` iskun (`0.65 – 1.3 s`)** hengitystaskuun (lyhentämällä rivin viimeistä pitkää nuottia `0.5` iskua) ja täytä pidemmät tauot kevyellä soitinvastauksella!
5. **Tahtilajit (`3/4`, `6/8`, `4/4`):**
   - `6/8`-tahtilajissa (`120 BPM`) 1/8-nuotti on `250 ms` (turvallinen!), mutta `160 BPM`:ssä jo `188 ms` (kiireinen). Jos tempo on nopea, kirjoita `6/8`-melodia pääosin pisteellisille neljäsosille ja harvoille kahdeksasosille (`3 + 3` -keinu).

---

## 5. Laulun sovittaminen miksaukseen (ettei tausta niele sanoja)

Vaikka kuiva `finnish_svs`-raita olisi kristallinkirkas, huono sovitustila voi tehdä siitä miksissä "puuroa":

- **Suojaa konsonanttialue (`2–5 kHz`) ja lämpöalue (`250–500 Hz`):** Jos piano, jouset tai syntikkapad soittavat paksuja sointuja samassa oktaavissa laulun kanssa, laulun sanat katoavat. Siirrä säestyssoinnut laulun alle tai halkaise ne sivuille (panorointi vasen/oikea), ja pidä laulu keskellä.
- **Vähemmän nuotteja laulun päälle:** Käytä rytmistä komplementaarisuutta — kun laulu liikkuu, tausta kannattelee; kun laulu hengittää tauolla, huilu/viulu/kitara vastaa.
- **Kevyt HPF + Send-huone:** Leikkaa laulusta alajyrinä (`80–100 Hz`), pidä kuiva laulu selvästi edessä ja syötä tilakaiku vain **`Studio Room (Send)`** -väylän kautta (`0.15–0.30`), ei märkänä insert-kaikuna!

---

## 6. Pikamuistilista ennen `✦ Render` -nappia

Katso oikean laidan **`Finnish Lyrics & Guard`** -palkin alareunaa:
- **Vihreä (`✓ SVS Crisp · 500ms/syl · G3–E4`):** kaikki 6 kriteeriä kunnossa — paina `✦ Render`!
- **Keltainen (`SVS High…` / `SVS Fast…` / `SVS Long…` / `SVS Empty tail…`):** korjaa rekisteri, äänireferenssi tai fraasin pituus ennen GPU-ajan kuluttamista.
- **Punainen (`OVERFLOW` / `SVS Too fast < 145ms`):** älä renderöi vielä — lisää nuotteja tai hidasta tavutiheyttä!
