# 08 · Noir-Bossa Nova: Savuinen keskiyön bossa Super Studiossa

> **Tiivistelmä:** Noir-bossa nova yhdistää brasilialaisen bossa novan (**suora 16-osa-clave + keinuva surdo-basso**) ja film noir -jazzin (**kromaattisesti laskevat mollisoinnut, puolidim- ja alteroidut dominantit, hiljainen yöklubitila**). Tärkein oivallus: *älä swingaa*, *älä lyö kovaa virveliä*, ja *anna yhden sävelen liukua puolisävelaskeleen kerrallaan*.

---

## 1. Mikä tekee Bossa Novasta *Noiria*?

Perinteinen Copacabana-bossa (esim. *Garota de Ipanema*) on aurinkoista, duurihenkistä ja usein `124–138 BPM`. **Noir-bossa** (Antônio Carlos Jobimin synkemmät balladinomaiset teokset kuten *Insensatez / How Insensitive* yhdistettynä Miles Davisin *Ascenseur pour l'échafaud* -yöjazziin ja Angelo Badalamentin *Twin Peaks* -sumuun) muuttaa neljä vipua:

| Osa-alue | Aurinkoinen bossa | Noir-bossa nova |
|---|---|---|
| **Tempo** | `124–138 BPM` | **`92–112 BPM`** (ihanteellinen aloitus: **`102 BPM`**) |
| **Harmonia** | `Imaj7 · II7 · ii7 · V7` | **Molli + kromaattinen sisä-ääni** (`Dm9 -> Dm(maj7) -> Dm7 -> Dm6`), `Em7b5 -> A7(b9,b13)` ja **tritonuskorvaus** `Eb7(#11)` |
| **Rummut** | Pirteä rimstick + shaker + agogô | **Kuiskiva rimstick** (MIDI `37`), **syvä surdo-potku** (`36`), **pehmeä vispilä/shaker** — *ei koskaan kovaa rock-virveliä* |
| **Soundi & tila** | Kuiva, lämmin akustinen nylonkitara | **Lämmin Rhodes + jousikaiku (`Spring Tank`)**, pyöreä puubasso, savuinen puhallin/huilu ja intiimi yöklubin huonekaiku |

---

## 2. Rytmin sydän: Suora Bossa Clave & Surdo-basso

> **Yleisin virhe:** Älä käytä jazz-trioliswingiä! Bossa nova perustuu **suoriin kahdeksas- ja kuudestoistaosiin** (*straight 8ths/16ths*). Keinuva fiilis syntyy **synkoopista** (etuiskuista), ei swing-suhteesta.

### A. 2 tahdin Bossa Clave (3–2) — Piano Roll -koordinaatit

Bossa novan selkäranka on **kahden tahdin** (8 iskun) epäsymmetrinen pulssi. Soita **sointukomppi** (Rhodes) ja **rimstick** (MIDI `37`) tähän rytmiin:

```text
Tahti:     | 1   .   2   .   3   .   4   .   | 1   .   2   .   3   .   4   .   |
Beat:       0.0 0.5 1.0 1.5 2.0 2.5 3.0 3.5   4.0 4.5 5.0 5.5 6.0 6.5 7.0 7.5
Rimstick:   X   .   .   X   .   .   X   .     .   X   .   .   X   .   .   .
(tai var.)  X   .   .   X   .   .   X   .     .   X   .   .   .   X   .   .
Comping:    C===.   .   C===.   .   C== .     .   C===.   .   C===.   .   .
```

- **Tahti 1 (3 iskua):** `beat 0.0`, `beat 1.5` (`2+`), `beat 3.0` (`4`).
- **Tahti 2 (2 iskua):** `beat 4.5` (`1+`), `beat 6.0` (`3`) — tai rennompi João Gilberto -versio: `beat 4.5` ja `beat 6.5` (`3+`).
- **Velocity-salaisuus:** Pidä rimstick hyvin hillittynä (`vel 48–66`) ja vaihda joka toinen isku hieman hiljaisemmaksi, jotta koneellisuus häviää.

### B. Surdo-basso (ja potku): Etuisku luo keinunnan

Bossa-basso **ei** kävele joka iskulla kuten bebop-jazzissa. Se vuorottelee **perussävelen (1)** ja **alhaalta haetun kvintin (5)** välillä, ja **ennakoi** seuraavaa iskua kevyellä kuudestoista- tai kahdeksasosaetuiskulla:

```text
Beat:       0.0       1.5  2.0       3.5  | 4.0       5.5  6.0       7.5
Basso:      D2 (1.4b) A1   A1 (1.4b) D2   | D2 (1.4b) A1   A1 (1.4b) Eb2 -> seuraava sointu!
Velocity:   84        58   76        60   | 84        58   76        62
Potku (36): K         k    K         k    | K         k    K         k
Velocity:   66        44   60        46   | 66        44   60        46
```

- Pitkä nuotti (`1.4` iskua) + lyhyt pehmeä etuisku (`0.4` iskua, `-20` velocityä) juuri ennen iskua `3` (`beat 1.5`) ja iskua `1` (`beat 3.5`).
- Kun potku (`MIDI 36`) seuraa täsmälleen tätä samaa **iso–pieni–iso–pieni** (`vel 66 / 44`) -kuviota, koko biisi alkaa hengittää kuin brasilialainen surdo-rumpu.

### C. Kuiskiva shaker (16-osapulssi)

Lisää `gestate_shaker_bells_v1` suorana 16-osavirtana (`0.25` iskun välein), mutta muotoile dynamiikka aaltoilevaksi joka iskulla:

- **Isku:** `54` · `26` · `42` · `28` (toistuu joka neljännesiskulla).
- Juuri kolmannen kuudestoistaosan (`42`) kevyt korostus saa shakerin "suhisemaan" eteenpäin ilman että se kuulostaa metronomilta.

---

## 3. Noir-harmonia: Kromaattinen liuku & tritonuskorvaus

Noir-bossa novan lumo ei tule monimutkaisista sointunimistä, vaan yhdestä yksinkertaisesta periaatteesta: **kun sointu vaihtuu, pidä yhteiset sävelet paikallaan ja liu'uta vain 1–2 säveltä puolisävelaskeleen alaspäin** (*voice leading*).

### Kierto 1: "Keskiyön katuvalo" (8 tahtia, D-molli — *Line Cliché*)

Katso, kuinka yksi sisä-ääni putoaa koko ajan puolisävelaskeleen: **`D -> C# -> C -> B -> Bb -> A`**!

| Tahti | Sointu | Basso | Rhodes-voicing (MIDI / sävelet) | Liikkuva sävel |
|---|---|---|---|---|
| 1 | `Dm9` | `D2` | `F3, A3, C4, E4` (`53, 57, 60, 64`) | lähtötilanne (`D` / `E` laulaa) |
| 2 | `Dm(maj7)` | `D2` | `F3, A3, C#4, E4` (`53, 57, 61, 64`) | **`C#4`** (salaperäinen noir-jännite!) |
| 3 | `Dm7` | `D2` | `F3, A3, C4, E4` (`53, 57, 60, 64`) | **`C4`** (laskeutuu puoliaskelen) |
| 4 | `Dm6` | `D2` | `F3, A3, B3, E4` (`53, 57, 59, 64`) | **`B3`** (lämmin doorinen varjo) |
| 5 | `Bbmaj7#11` | `Bb1` | `F3, A3, D4, E4` (`53, 57, 62, 64`) | basso putoaa `Bb`:lle, `E4` jää leijumaan! |
| 6 | `Em7b5` | `E2` | `G3, Bb3, D4, G4` (`55, 58, 62, 67`) | **`Bb3`** (puolidim = puhdasta film noiria) |
| 7 | `A7(b9,b13)` | `A1` | `G3, Bb3, C#4, F4` (`55, 58, 61, 65`) | **`C#4` + `Bb3` + `F4`** (tumma dominantti) |
| 8 | `Dm6/9` | `D2` | `F3, B3, E4, A4` (`53, 59, 64, 69`) | pehmeä laskeutuminen (ei kirkas kolmisointu!) |

### Kierto 2: Tritonuskorvaus (*Salainen noir-liuku*)

Korvaa tahdin 7 `A7(b9)`-sointu **tritonuksen päässä olevalla dominantilla** **`Eb7(#11)`**:

- **`Em7b5`** (`E2` | `G3, Bb3, D4, G4`)
- **`Eb7(#11)`** (`Eb2` | `G3, Db4, F4, A4`) — basso liukuu kromaattisesti **`E -> Eb -> D`**!
- **`Dm6/9`** (`D2` | `F3, B3, E4, A4`) — lähes jokainen ääni laskeutuu täsmälleen puolisävelaskeleen!

> **Kokeile tämä heti koskettimistolla:** Soita pelkkä `Em7b5 -> Eb7(#11) -> Dm6/9` bossa-rytmillä. Se kuulostaa välittömästi 1960-luvun ranskalais-brasilialaiselta rikoselokuvalta.

### Kierto 3: B-osa / Sateinen silta (8 tahtia — lyhyt valonpilkahdus varjossa)

Kun A-osa on pyörinyt 16 tahtia, B-osa siirtyy hetkeksi neljännelle asteelle (`Gm9`) ja kurkistaa `Fmaj9`-duuriin ennen kuin palaa takaisin yöhön:

`Gm9` (2 t.) -> `C13` (2 t.) -> `Fmaj9` (1 t.) -> `Bbmaj7` (1 t.) -> `Em7b5` (1 t.) -> `A7(b9)` (1 t.) -> takaisin `Dm9`!

---

## 4. Melodia ja laulu: Kuiskaus voittaa huudon

Noir-bossa novan melodia (soolo tai laulu) elää **tilasta ja pidättyvyydestä**:

1. **Aloita myöhässä:** Aloita fraasi usein tahdin `beat 1.5` tai `beat 2.0` kohdalta — älä aina ykkösiskulta.
2. **Rakastu 9.- ja b9-säveliin:** Pidä melodian pitkä sävel `Dm9`:n päällä **`E4`/`E5`** (nooni) tai **`B4`** (seksti) ja `A7b9`:n päällä **`Bb4`** -> liukuu **`A4`**:lle kun `Dm6/9` saapuu.
3. **Sallittu hiljaisuus:** Jos melodia laulaa 2 tahtia, anna Rhodesin ja surdo-basson hengittää yksin seuraavat 1–2 tahtia.
4. **Suomenkielinen noir-laulu (SVS v3):**
   - Käytä äänenä matalaa pehmeää ääntä (`fi_alto_pop.flac` tai `fi_bass_folk.flac`).
   - Laske voima alas ja nosta hengittävyys ylös: `vocal_effort: 0.25–0.38`, `vocal_breathiness: 0.45–0.65`.
   - Lyhyet, lakoniset yökuvat toimivat parhaiten (*sade ikkunassa, kylmä kahvi, viimeinen raitiovaunu, tyhjä laituri*).

---

## 5. Valmis Super Studio -orkesteri (Gestate WASM -resepti)

Kaikki nämä soittimet ja efektit löytyvät suoraan Super Studiosta — syötä nupit, panoroinnit ja HPF:t suoraan mikseriin:

| Raita | Voice (`model_ref`) | Keskeiset nupit | Pan & Taso | FX-ketju |
|---|---|---|---|---|
| **Rhodes (Comping)** | `gestate_epiano_v1` | `tine_amt=0.32`, `warmth=0.78`, `tremolo=0.22`, `reverb_mix=0.30` | `pan -0.22`, `-5 dB` | `hpf 130 Hz` -> `gestate_spring_tank_v1` (`wet=0.22, dwell=0.48`) |
| **Puubasso (Surdo)** | `gestate_moog_sub_v1` | `wave=0.18`, `fat=0.28`, `cutoff=0.24`, `resonance=0.10`, `shape=0.24` | `pan 0.0`, `-2.5 dB` | `hpf 32 Hz` -> `eq3 (high -3 dB)` -> `comp (SC: #drums)` |
| **Rimstick & Potku** | `gestate_drums_v1` | `punch=0.38`, `tone=0.40`, `room_mix=0.24` | `pan 0.0`, `-3 dB` | `hpf 36 Hz` -> `eq3 (high -1.5 dB)` |
| **Vispilä / Shaker** | `gestate_shaker_bells_v1` | `shimmer=0.32`, `shake=0.68`, `body=0.42`, `room=0.24` | `pan +0.32`, `-10 dB` | `hpf 900 Hz` |
| **Noir-puhallin (Lead)** | `gestate_windpipe_v1` | `reed_buzz=0.32`, `bore_res=0.74`, `room_mix=0.34` | `pan +0.10`, `-2 dB` | `hpf 220 Hz` -> `delay (wet=0.16, 1/4-nuotti)` -> `ch_room` (`0.38`) |
| **Noir-jousi (vastamelodia)** | `gestate_violin_v1` tai `gestate_erhu_v1` | `body_warmth=0.76`, `reverb_mix=0.34` (+ *Slide* & *Vibrato* -nuottikuoret!) | `pan -0.18`, `-4.5 dB` | `hpf 220 Hz` -> `ch_room` (`0.42`) |
| **Yösumu (Pad)** | `gestate_stereopad_v1` | `brightness=0.22`, `detune_amt=0.44`, `spread_amt=0.76`, `reverb_mix=0.48` | `pan 0.0`, `-13 dB` | `hpf 240 Hz` -> `comp (SC: #lead)` |
| **Sateen pisarat (valinnainen)** | `gestate_waterdrop_v1` | `bloop=0.46`, `size=0.38`, `splash=0.24`, `ripples=0.58`, `cave=0.52` | `pan ±0.35`, `-12 dB` | `ch_room` (`0.46`) |

> **BPM-lukittu viive (`102 BPM`):** Neljäsosaviive = `60000 / 102 = 588.2 ms`, pisteellinen kahdeksasosa = `441.2 ms`.

---

## 6. 64 tahdin sovituskaava (`102 BPM` ≈ `2:30`)

Sovella [oppaan 03 vähentävää sovittamista](03-vahentava-sovittaminen.md) näin:

1. **Tahdit 1–8 · Sade & Katuvalo (Intro):** Pelkkä Rhodes (`Kierto 1`, hiljaa) + harvat sadepisarat. Viimeisessä 2 tahdissa rimstick herää.
2. **Tahdit 9–24 · A-osa (16 t.):** Surdo-basso, pehmeä potku ja shaker liittyvät mukaan. Tahdissa 17 noir-puhallin tai kuiskiva laulu astuu sisään.
3. **Tahdit 25–32 · B-osa (8 t.):** `Gm9 -> C13 -> Fmaj9 -> Bbmaj7 -> Em7b5 -> A7(b9)`. Yösumu-padi aukeaa pehmeästi alle, jousi vastaa puhaltimelle.
4. **Tahdit 33–48 · Soolo & Yöklubi (16 t.):** Rhodes-soolo tai hidas viulu/puhallin-improvisaatio `Kierto 1 + Tritonuskorvaus` -pohjan päälle. Pidä dynamiikka silkkisenä — älä paisuta pop-huipuksi!
5. **Tahdit 49–56 · Breakdown (8 t.):** **Pudota basso ja potku pois!** Jäljelle jäävät vain Rhodes, kuiskiva shaker ja yksinäinen puhaltimen teema.
6. **Tahdit 57–64 · Outro (8 t.):** Basso palaa pehmeästi 4 tahdiksi, ja viimeiset 4 tahtia jäävät leijumaan `Dm6/9 <-> Eb7(#11)` -vuorotteluun kunnes pelkkä viimeinen Rhodes-sointu (`Dm6/9`) ja sadepisara jäävät soimaan jousikaikuun.

---

## 7. 10 minuutin harjoitus Super Studiossa (heti kokeiltavaksi)

1. Luo uusi projekti, aseta `#bpm = 102` ja `#key = D minor`.
2. Syötä ensin **2 tahdin rimstick + surdo-potku** (`0.0, 1.5, 3.0, 4.5, 6.0`) ja **2 tahdin surdo-basso** (`D2 / A1`). Laita `Loop` päälle ja kuuntele kunnes keinu tuntuu kehossa.
3. Syötä **8 tahdin Kierto 1** Rhodesille (`gestate_epiano_v1`) noudattaen bossa-claven iskupaikkoja (`0.0, 1.5, 3.0, 4.5, 6.0`).
4. Kytke Korg-koskettimistosi (`▦ MIDI`) ja kytke päälle **MIDI Jam Auto-Split** (`2.5 s` tauko). Valitse `gestate_windpipe_v1` (Noir-puhallin) ja improvisoi rauhallisesti **vain viidellä sävelellä** (`D5, E5, F5, A5, Bb5` — plus `C#5` A7-tahdissa!), pitäen pitkiä taukoja fraasien välissä.
5. Super Studio leikkaa jokaisen luontevan fraasin omaksi `Noir Solo 1`, `Noir Solo 2`, `Noir Solo 3` -fraasikseen — ja sinulla on jo oikea noir-bossa-kappaleen ydin käsissäsi!
