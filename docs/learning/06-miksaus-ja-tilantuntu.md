# 06 — Miksaus ja tilantuntu

Miksaus ei ole maagisten efektien kasaamista, vaan **selkeyden ja kolmiulotteisen tilan rakentamista**. Hyvä nyrkkisääntö: **80 % miksauksesta on äänenvoimakkuustasoja (faderit) ja panorointia, 20 % EQ:ta, dynamiikkaa ja tilaefektejä**.

---

## 1. Miksauksen järjestys (älä aloita kaikista efekteistä kerralla)

1. **Karkea tasapaino (*Static Mix*):** Vedä kaikki faderit alas ja nosta elementit sisään tärkeysjärjestyksessä:
   - ensin **ankkuri** (laulu tai päämelodia + rummut + basso),
   - sitten **harmonia** (Rhodes, piano, kitara, padit),
   - lopuksi **mausteet** (shaker, kellot, efektit).
   - Jätä master-mittariin reilusti pelivaraa (`-6 … -3 dBFS` huiput ennen master-limiteriä).
2. **Alataajuussiivous (`HPF`):** Leikkaa ylipäästösuotimella pois sellainen matala jyrinä, jota kyseinen soitin ei tarvitse:
   - Sub-basso / Kick: `28–32 Hz` (siivoaa kuulumattoman DC-jyrinän pois limiteriä syömästä).
   - Keskirekisterin Moog / kitara / laulu: `85–120 Hz`.
   - Rhodes / Piano / Pad / Lead: `180–260 Hz`.
   - Shaker / Hi-hat / Kellot: `320–1200 Hz`.
3. **Keskialueen rauhoitus (`EQ3`):** Jos miksaus tuntuu "tukkoiselta" tai "pahviselta", syyllinen on lähes aina liian moni soitin `250–600 Hz` alueella. Leikkaa mieluummin **-1,5 … -3 dB pois taustasoittimilta** kuin nostat kaikkea ylöspäin.
4. **Dynamiikka (`Comp` & `SC: #key`):** Tasoita vain niitä raitoja, jotka hyppivät liikaa (laulu, terävät perkussiot, basso), ja käytä sidechainia (`SC: #drums` tai `SC: #lead_vocal`) tekemään tilaa tärkeimmälle äänelle.
5. **Tilantuntu (Kaiku & Viive):** Lisää syvyys vasta lopuksi — kuiva miksaus on helppo kastella, mutta uivaa miksausta on mahdoton kuivattaa.

---

## 2. Kolmiulotteinen tilakuva: leveys, korkeus, syvyys

Ajattele kappaletta laatikkona, jossa jokaisella soittimella on oma paikkansa:

| Ulottuvuus | Millä sitä ohjataan? | Käytännön nyrkkisääntö |
|---|---|---|
| **Leveys (Vasen ↔ Oikea)** | `Pan` & stereo-FX (`Tape Chorus`, `Stereo Pad`) | Pidä **Potku, Basso, Virveli ja Päälaulu keskellä (`0.0`)**. Asettele Rhodes, kitarat, Moog-vastariffit, shakerit ja kellot vastapainoksi vasemmalle ja oikealle (`±0.15 … ±0.40`). |
| **Korkeus (Alas ↔ Ylös)** | Taajuusalue & oktaavivalinta | Katso [opas 04](04-soundivalinta-ja-sound-design.md) — matalat alhaalla, kirkkaat ylhäällä. |
| **Syvyys (Lähellä ↔ Kaukana)** | Kuiva/märkä-suhde (`Send`), yläpään kirkkaus, viive | **Lähellä:** kuivempi, kirkkaampi, tiukempi (päälaulu, basso, rummut). **Kaukana:** enemmän huonekaikua (`ch_room`), hieman tummempi yläpää (padit, kellot, taustakuoro). |

---

## 3. Yhteinen huone ja BPM-lukittu viive

- **Käytä yhteistä Send-huonetta (`Studio Room`):** Kun eri soittimet lähettävät hieman signaalia samaan paluukanavaan (`Send`), ne kuulostavat siltä kuin bändi soittaisi *samassa tilassa* eikä kymmenessä eri kylpyhuoneessa.
  - Basso & Kick: `0.00–0.08` (pidä pohja tiukkana!).
  - Moog / Rummut: `0.10–0.16`.
  - Rhodes / Lead / Laulu: `0.18–0.26`.
  - Pad / Kellot / Taustakuoro: `0.28–0.40`.
- **Lukitse viiveaika kappaleen tempoon (`60000 / BPM`):**
  - Esimerkki **78 BPM**: 1/4-nuotti = `769,2 ms`, **1/8-nuotti = `384,6 ms`**, **pisteellinen 1/8 = `576,9 ms`**.
  - Esimerkki **120 BPM**: 1/4-nuotti = `500 ms`, **1/8-nuotti = `250 ms`**, **pisteellinen 1/8 = `375 ms`**.
  - Tempoon lukittu viive (esim. `Lead` 1/8-viiveellä, `Bronze Bell` pisteellisellä 1/8:lla) tuo tilaa ja syvyyttä ilman että se sotkee rytmiä yhtä helposti kuin pitkä kaiku.

---

## 4. Miksaus Super Studiossa

- **Jaetut `fx_chain`-ketjut & `Fork` (`WRK-079`):** Voit sitoa esimerkiksi kaikki taustasynat tai taustalaulut samaan `fx_chain`-ketjuun Mixer FX Rackin **`Chain:`**-valikosta (`⇄ ×N` -merkki näyttää jaettujen kanavien määrän) — yksi EQ- tai sidechain-muutos vaikuttaa kaikkiin kerralla! Jos yksi kanava tarvitsee oman säädön, paina **`Fork`** irrottaaksesi sille oman kopion.
- **Taustan väistäminen laulun tai päämelodian edestä:** Laita kilpailevan keskialueen soittimen (pad, jouset, kitara) kompressoriin `SC: #lead_vocal` — jo `-2 dB` ducking tekee suomenkielisistä sanoista kristallinkirkkaita ilman, että tausta tuntuu katoavan.
- **WASM FX -luonneketjut:** Kokeile mausteena `gestate_tape_chorus_v1` (lämmin leveys Rhodesille/syntikoille), `gestate_spring_tank_v1` (dub/retro-jousikaiku) tai `gestate_shimmer_reverb_v1` (kimalteleva avaruus B-osaan).
- **Hiljaisen kuuntelun testi:** Laske kuunteluvoimakkuus hyvin hiljaiseksi. Jos päämelodia, virveli ja basson ydin erottuvat yhä selkeästi, miksauksen tasapaino on kohdallaan!

---

## 5. 25 minuutin harjoitus: Kolmen minuutin selkeytys

1. Avaa valmis tai keskeneräinen kappale Mixerissä ja kuuntele sen tihein kohta (Drop / Kertosäe) loopilla (`Loop`).
2. Käy läpi jokainen kanava yksi kerrallaan:
   - Lisää `HPF` kaikille muille paitsi bassolle ja potkulle.
   - Tarkista panorointi: ovatko kaikki soittimet vahingossa keskellä `0.0`? Levitä 2–4 taustaelementtiä peilikuviksi (`-0.25` / `+0.25`).
   - Kokeile mykistää (`M`) yksi kerrallaan jokainen taustakerros — nosta tai laske tasoja `1–2 dB` kerrallaan.
3. Tee A/B-vertailu ennen ja jälkeen hiljaisella äänenvoimakkuudella (sekä jos mahdollista läppärin/puhelimen kaiuttimilla, jotka paljastavat keski-alabasson puuron armottomasti).
