# 04 — Soundivalinta ja sound design

Hyvä miksaus alkaa kauan ennen ensimmäistäkään EQ:ta tai kompressoria: **kun valitset soittimet niin, että jokaisella on oma taajuustaskunsa ja luonteensa, kappale kuulostaa selkeältä jo pelkillä fadereilla**.

Tämä opas käy läpi:
1. Miksi soundivalinta ratkaisee enemmän kuin kymmenen efektiä.
2. Synteesin neljä perusvipua, joilla muovaat minkä tahansa WASM-syntikan omaksesi.
3. Kerrostamisen (*layering*) säännöt ilman taajuuspuuroa.
4. Super Studion työkalut elävään soundiin (CC-Learn, fraasiautomaatio, P-Lockit, `Auto-Split`-jamittelu).

---

## 1. Taajuustaskut: jokaiselle äänelle oma tontti

Yleisin syy sumeaan kappaleeseen on, että kolme soitinta taistelee täsmälleen samalla keski-alarekisterillä (`150–500 Hz`). Jaa kappaleen soitinpaletti ensin rooleihin:

| Taajuusalue | Rooli kappaleessa | Esimerkkejä Super Studiossa |
|---|---|---|
| **30–120 Hz** *(Sub & pohja)* | Kappaleen fyysinen paino ja peruspulssi | `gestate_acid_303_v1`, `gestate_moog_sub_v1`, `gestate_reese_bass_v1`, `gestate_drums_v1` (Kick) |
| **120–400 Hz** *(Lämpö & runko)* | Basson yläsävelet, matalat soinnut, vastariffit | `gestate_moog_sub_v1` (keskirekisteri), `gestate_tuba_v1`, `gestate_djent_guitar_v1`, matalat jouset |
| **400 Hz–2,5 kHz** *(Kertova keskialue)* | Päämelodia, laulu, sointukomppi | `finnish_svs` (laulu), `gestate_epiano_v1`, `gestate_polysaw_v1`, `gestate_erhu_v1`, `gestate_choir_v1` |
| **2,5–12 kHz** *(Ilma & kimallus)* | Rytminen kiilto, aksentit, tilantuntu | `gestate_shaker_bells_v1`, `gestate_bronze_bell_v1`, `gestate_triangle_v1`, `gestate_cymbal_plate_v1`, hi-hatit |

> **Kontrastin sääntö:** Jos kaksi soitinta soittaa samassa rekisterissä yhtä aikaa, tee niistä *erilaisia* — esimerkiksi terävä, lyhyt hyökkäys (*pluck / 303*) pehmeän, pitkän tekstuurin (*Stereo Pad / Choir*) päällä.

---

## 2. Synteesin neljä perusvipua

Sinun ei tarvitse osata koodata syntetisaattoria ymmärtääksesi sound designia. Lähes kaikki elektroninen ja fysikaalinen muokkaus palautuu neljään vipuun:

1. **Äänilähde (*Wave / Material / Tract*):**
   - Sini- ja kolmioaalto ovat pehmeitä ja pyöreitä (sub, huilu, lämmin Rhodes).
   - Saha- ja kanttiaalto ovat täynnä yläsäveliä — ne leikkaavat läpi miksauksesta ja reagoivat dramaattisesti suotimeen (Acid 303, Polysaw, Reese).
   - Fysikaalisissa WASM-kaseteissa samaa roolia hoitavat materiaalinupit (`body_wood`, `skin_tone`, `alloy`, `vowel`).
2. **Suodin (*Cutoff* & *Resonance*):**
   - **`Cutoff`** päättää, kuinka paljon kirkkaita yläsäveliä pääsee läpi. Suljettu suodin (`cutoff` lähellä `0`) tekee Acid 303:sta kuplivan, kumimaisen pohjan; avautuva suodin herättää saman basson huutamaan ja kurnuttamaan huippukohdassa.
   - **`Resonance`** korostaa suotimen rajataajuutta ja antaa soundille "kärjen" tai "vinkunan". Maltilla se tuo persoonaa, liikaa se syö basson pohjaa.
3. **Verhokäyrä (*Attack / Decay / Env Mod*):**
   - Lyhyt `decay` tekee kuviosta tiukan, rytmisen ja kuplivan; pitkä `decay` muuttaa saman kuvion leveäksi ja laulavaksi.
   - **`Env Mod`** määrää, kuinka paljon jokainen nuotin alku potkaisee suodinta hetkeksi auki — elektronisen funkin ja acidin salainen mauste.
4. **Liike (*Automation / Modulation / Note Shells*):**
   - Staattinen syntikka väsyttää korvan 8 tahdissa. Jo pieni hidas `cutoff`-, `vowel`- tai `tremolo`-liike tekee äänestä elävän soittimen.

---

## 3. Kerrostamisen kolme sääntöä

Kerrostaminen (*layering*) tekee soundista ison — mutta vain jos jokaisella kerroksella on selkeä tehtävä:

- **Älä kerrosta samaa päällekkäin:** Kaksi lähes samanlaista bassoa tai kaksi täyttä sointupadia samalla oktaavilla tekevät äänestä vain vaihevirheisen ja sumean.
- **Jaa työ kolmeen rooliin:** Esimerkiksi (1) **puhdas alataajuus** (`Moog` / `Acid 303`), (2) **keskialueen luonne ja harmonia** (`Rhodes` / `Polysaw`), ja (3) **ylärekisterin isku tai kimallus** (`Bronze Bell` / `Shaker`).
- **Tarkista mykistysnapilla (`M`):** Jos kerroksen mykistäminen ei tee kappaleesta köyhempää (tai tekee siitä jopa selkeämmän!), poista kerros rohkeasti.

---

## 4. Sound design Super Studiossa

- **Kasettiselain & 2D-sointikartta:** Etsi nopeasti luonne-eroja 29 WASM-syntikan ja 14 WASM-FX:n joukosta — ja lue kasetin keltainen **`◆ Playing Tip`** -laatikko Voice Editorissa (esim. `Erhu` vaatii pitkät `slide`-liutukset, `Choir` herää eloon `vowel`-automaatiolla, `Djent Guitar` vaihtaa chugista voimasointuun `palm_mute`-nupilla).
- **Vaihda soitin lennossa rikkomatta nuotteja:** Kokeile samaa fraasia eri äänillä (`Switch Voice` / `♪ Voice →`). Usein oikea soundi löytyy 10 sekunnissa ilman yhdenkään nuotin siirtämistä.
- **Elävöitä nuppeja kolmella tavalla:**
  1. **MIDI CC-Learn:** Klikkaa Voice Editorissa nupin vierestä **`CC`**-pilleriä, väännä koskettimiston nuppia, ja tallenna pyyhkäisy suoraan fraasiin tai raidalle (`● Rec CC`). Kun haluat nupin takaisin vapaaksi, klikkaa sinistä `CCxx`-pilleriä kerran.
  2. **Fraasiautomaatio (`+∿`):** Piirrä `knob.cutoff`-, `knob.vowel`- tai SVS v3 `vocal.effort` / `vocal.breathiness` -käyrä suoraan fraasin sisään — se kulkee fraasin mukana jokaiseen kohtaan kappaleessa.
  3. **Elektron P-Lockit (`Steps`):** Lukitse yksittäiselle 16-osalle räväkkä `cutoff`- tai `vowel`-piikki ilman erillistä käyrää.
- **Ideoiden kalastelu koskettimistolla (`Auto-Split`):** Avaa `▦ MIDI`, kirjoita `Auto-Split`-kenttään perusnimi (esim. `Soundi` tai `Riffi`) ja kokeile eri sointuja tai nuppiasentoja rauhassa taukoja pitäen — saat kerralla siistin sarjan nimettyjä fraaseja vertailtavaksi.

---

## 5. 20 minuutin harjoitus: Yksi riffi, kolme maailmaa

1. Ota yksi 4 tahdin bassoriffi tai melodia ja valitse sille `gestate_acid_303_v1` tai `gestate_moog_sub_v1`.
2. Tallenna siitä kolme erilaista luonnetta pelkkiä nuppeja ja suodinautomaatiota säätämällä:
   - **Suljettu ja kupliva** (matala `cutoff`, lyhyt `decay`, selkeä `resonance`).
   - **Avoin ja laulava** (`cutoff` aukeaa 4 tahdin yli fraasiautomaatiolla).
   - **Avaruus/efektoitu** (lisää mikserissä `gestate_tape_chorus_v1` tai `gestate_shimmer_reverb_v1`).
3. Kuuntele kaikki kolme peräkkäin ja merkitse `#project.notes`-muistiinpanoon, missä kohdassa kappaletta (Intro, Lift, Bridge, Drop) kukin luonne toimisi parhaiten.
