# Super Studio

**Provenance-First DAW & Super-Instrument 2.0** — kevyt, paikallisesti toimiva sävellysympäristö suomenkieliselle laulusynteesille (`SVS 2.0`), polyfonisille akustisille studiosoittimille (`Stem Synth v1`), elävälle syntetisaattoriohjaukselle (`Gesture Controller v1`) ja läpinäkyvälle DAG-miksaukselle.

> Kaikki mallit ajavat paikallisesti alle **`2.5 GB` VRAM:ssa** (esim. Intel Arc XPU / kuluttaja-GPU / CPU) ilman raskaita 4B-malleja ja ovat ladattavissa Hugging Facesta:
> **[`henrituhola/super-studio-models`](https://huggingface.co/henrituhola/super-studio-models)** (`cc-by-nc-sa-4.0`)

---

## Pika-aloitus

```bash
# 1. Lataa Super-Instrument 2.0 -mallit paikalliseksi (~968 MB)
hf download henrituhola/super-studio-models --local-dir ~/super-studio-models

# 2. Käynnistä Super Studion natiivi Vulkan GPU -työpöytästudio (Gesso + nolla-GIL C-audio)
python3 -m ui --project ~/super-studio-projects/oma-biisi --gesso
#    (Tai vanha 4-linssinen selainsovellus: python3 -m ui --project /tmp/oma-biisi --port 8787)

# 3. Generoi 6-kanavaiset 100 Hz ilmaisukäyrät (esim. Gestatelle / CV / MPE)
python3 -m engine.gesture_engine --midi melodia.mid --style bowed_strings --out-prefix /tmp/ctrl

# 4. Tarkista projektien eheys tai paketoi itsenäinen portable-projekti (.zip / assets + wasm)
python3 tools/bundle_project.py --check ~/super-studio-projects/oma-biisi

# 5. Rakenteelliset portit ja offline-yksikkötestit
python3 tools/gate.py && pytest -q tests
```

### Mukana olevat mallit (`~/super-studio-models`)
- **`finnish_svs_v2.pt` (78.9M) + `finnish_svs_flow_expr_v2.pt` (9.4M):** Suomenkielinen Flow-Matching-laulusyntetisaattori + zero-shot-äänikloonaus (4–8 s kuivasta ääninäytteestä) + luonnollinen vibrato ja kestodynamiikka.
- **`stem_synth_v1.pt` (58.5M):** Polyfoninen 88 koskettimen MIDI-to-Stem-syntetisaattori 12 kuivalle studiosoittimelle (`piano`, `electric_piano`, `acoustic_guitar`, `electric_guitar`, `bass`, `violin`, `cello`, `strings`, `woodwind`, `brass`, `organ`, `synth_pad`).
- **`gesture_controller_v1.pt` (5.75M):** Yleiskäyttöinen MIDI → 6-kanavainen 100 Hz suoritusohjain (`pitch_dev_cents`, `amplitude`, `brightness`, `noisiness`, `onset_impulse`, `voicing`) syntetisaattoreille (JSON, CSV, 6-ch CV WAV, NPZ, Gestate `List Envelope`).
- **Kannettavat Gestate WASM -kasetit (`models/wasm/` & `models/wasm_fx/`):** 25 fysikaalisen mallinnuksen `.wasm`-syntetisaattoria (mm. katedraalikuoro, erhu, theremin, Rhodes FM -sähköpiano, Stereo Pad, viulu, tuuba, bottleneck, marimba/glockenspiel, pronssi- & monoliittikello, rummut, triangeli, Acid 303, Moog Sub, stepper-moottori, miekka & vesipisara) ja 12 stereo-WASM-efektikasettia (mm. Shimmer Reverb, Spring Tank, Tape Chorus, Leslie Rotary, Resonator Sat, Tape Loop, Tape Memory 5s, Chalk Bow, Vintage Robot, 8-Bit Crush, Posterize) ilman GPU-vaatimusta.

---

## Muistiinpano: Miksi pienet, kuivat ja rajoitetut mallit voittivat 4B-jättiläisen?

Joulukuussa 2026 huomasimme käytännön biisejä tehdessä yllättävän asian: vaikka **58.5M `Stem Synth`** ja **78.9M `SVS 2.0`** ovat ~60× pienempiä kuin 4B ACE-Step ja niissä on rajatumpi soitin- ja äänipaletti, **niillä tehdyt kappaleet kuulostivat selvästi paremmilta, elävämmiltä ja musiikillisemmilta**. Syy ei ole sattuma, vaan neljä perustavanlaatuista lakia:

1. **Nöyrä studiomuusikko vs. "liian avulias" pop-tuottaja:**
   - Suuri 4B-malli on koulutettu miljoonilla valmiiksi masteroiduilla kaupallisilla kappaleilla. Se ei osaa pysyä syrjässä: se leipoo joka raitaan oman radiokompressionsa, huonekaikunsa, karrikoidut pop-kliseensä ja ylimääräiset särönsä. **Vapaa jättiläinen tuli säveltäjän tielle.**
   - Pienet kuivat mallit tekevät täsmälleen sen, mitä nuotti, foneemi ja mikseri pyytävät — tila, dynamiikka ja maku jäävät ihmiselle.
2. **Tarkka fysiikka voittaa ison arvailun:**
   - 4B yrittää tekstipromptista *arvata* samanaikaisesti tavutuksen, nuottien ajoituksen, instrumentin, huonekaiun ja miksauksen — valtava osa kapasiteetista kuluu arvailuun.
   - Erikoistuneet mallit saavat täsmällisen totuuden (suomen IPA-foneemit + 100 Hz F0 / 88 koskettimen polyfoninen MIDI-rulla), jolloin **koko kapasiteetti menee 100 % elävään sointiin ja fraseeraukseen**.
3. **Kaikki soittimet samassa oikeassa huoneessa:**
   - Kun 4B-mallin 5 eri raitaa pinotaan päällekkäin, jokaisella on valmiiksi *eri* huonekaiku ja *eri* kompressio — ne eivät koskaan sulaudu samaksi bändiksi.
   - Kun jokainen stemmi on aidosti kuiva, Super Studion mikseri voi sijoittaa ne **yhteen yhteiseen konserttisaliin tai katedraaliin**, kaivertaa laululle oman taajuustaskun ja antaa `tail_sec`-jälkisointien hengittää saumattomasti jaksojen yli.
4. **Rajoitteet + 4 sekunnin iteraatio = oikea soitin:**
   - Kun uuden idean kuulee 4 sekunnissa minuutin sijaan, uskaltaa kokeilla rohkeita temppuja (*"entä jos pudotan käheän äänen oktaavia alemmas `D2`:een?"*). Oikean musiikin laatu ei tule loputtomasta timbre-valikoimasta, vaan siitä, että **soitin tottelee muusikkoa**.

---

## Muusikon kenttäopas Super Studioon

Käytännön oppeja ja temppuja, jotka syntyivät oikeita biisejä (*Yön Kirkas Kaiku*, *Keinotekoinen Blues*, *Ruudun Valossa*, *Revontulten Kammari*, *Varjojen Katedraali*, *Yöjuna Boogie*, *Kesy Kissa*, *Kelkun*, *Musiikki elää*) tehdessä.

### 0. Menetelmä muovaa kappaleen — valitse prosessi biisin mukaan
Yksi tärkeimmistä oivalluksista Super Studiota käyttäessä on, että **erilaiset biisinrakennusmenetelmät tuottavat luonnostaan täysin erilaisia kappaleita**. Työtapa ja prosessi kannattaa siis valita suoraan sen mukaan, *millaista* kappaletta haluaa tehdä — ei pakottaa jokaista biisiä samaan kaavaan:

- **Käsin maalattu melodia + veistetty soitin (`Phrase` + WASM-soitin):** Kun aloitat yhdestä viattomasta, omin käsin piirretystä melodiasta ja ruuvaat sille oman fysikaalisen sointivärin (esim. puinen marimba/xylo + helähtävä triangeli kuten *Kelkussa*), kappaleesta syntyy intiimi, satumainen ja melodiasidonnainen.
- **Soinnut + Fraasimaski + sanat edellä (`Chords` + `Mask` + `Lyrics`):** Kun rakennat ensin sointupohjan, kytket Piano Rollin `Mask`-ohjaimen päälle ja etsit sanojen hengityksen ja rytmin suoraan laulufraasiin (kuten *Musiikki elää* -kappaleessa), musiikki alkaa hengittää lyriikan ehdoilla.
- **Groove & proseduraalinen algebra (`ƒ Lab` + `Follow Chords` + `Swing` + muovailtava rytmiruudukko):** Kun lähdet liikkeelle 1–2 tahdin svengaavasta riffistä, kytket `Follow Chords` -seurannan 12 tahdin blues-kiertoon ja maustat `Grace`/`Fall`/`Sustain`-nuottikuorilla (kuten *Yöjuna Boogiessa* ja *Kesyssä Kissassa*), syntyy tiukka, fyysisesti svengaava bändikappale.
- **Vähentävä sovittaminen (huippulooppi → marmorilohkare → veistäminen):** Kun rakennat ensin 8 tahdin täyden Dropin/kertosäkeen, monistat sen koko kappaleen mittaiseksi ja veistät introt, suvannot ja nousut esiin elementtejä poistamalla, syntyy hypnoottinen, yhtenäinen ja jännitteellä leikkivä elektroninen tai riffivetoinen biisi (katso [docs/learning/03-vahentava-sovittaminen.md](docs/learning/03-vahentava-sovittaminen.md)).
- **Partituuri & moniääninen kontrapunkti (`Track` — `Time | Roll | Sheet`):** Kun kirjoitat useampaa raitaa päällekkäin haamunuottien ja moniviivastoisen nuottinäkymän yli (suoraan elävillä Draft-klipeillä ennen lopullista renderöintiä), huomio siirtyy luonnostaan äänten väliseen harmoniaan ja kamarimusiikilliseen vuoropuheluun.

Juuri siksi Super Studio pitää kaikki nämä työtavat saman yhtenäisen DAG-graafin päällä: voit jopa vaihtaa menetelmää kesken saman kappaleen, kun biisin tarina kääntyy uuteen vaiheeseen.

**Ja tärkein kaikista — älä kiirehdi:** Kun rauhoittuu ja antaa kappaleen hengittää omaan tahtiinsa, musiikki tulee lähes itsestään.

### 1. Sävellys ja harmonia: "Basso paljastaa soinnut"
- **Aloita yhdestä riffistä:** Sinun ei tarvitse osata sointuteoriaa etukäteen. Kirjoita ensin yksi mieleenpainuva melodia tai kitarariffi (esim. *Varjojen Katedraalin* 3 tahdin `Doom intro`).
- **Etsi 1 juurisävel per tahti:** Kokeile melodian pisimpien, painokkaimpien iskujen alle yhtä matalaa bassonuottia per tahti (esim. D-mollissa `D → Bb → G → A`). Kun basso ja ylämelodia soivat hyvin yhteen, keskelle jäävät soinnut täyttyvät lähes itsestään.
- **Epäsymmetria on vahvuus:** Älä pakota omintakeista `3 + 7` tahdin riffiä väkisin `4 + 8`:aan, jos se rullaa luontevasti — pienet yllätykset pitävät kuulijan korvat hörölle.

### 2. Sovitus: "Riisu ennen kuin kasvatat"
- **Kontrasti luo voiman:** Jos kaikki soittimet soivat alusta loppuun, korva turtuu 10 sekunnissa.
- **Kertosäkeen salaisuus:** Jos haluat kertosäkeen räjähtävän isoksi, älä nosta sen äänenvoimakkuutta — **ota jokin iso soitin (kuten jouset) pois säkeistöstä** ja tuo se sisään vasta kertosäkeessä!
- **Kerrostalo-ajattelu (rekisterit):** Anna jokaiselle soittimelle oma korkeuskerroksensa:
  - *Alakerros (`D2–A2`):* basso (tai basso profundo -laulu)
  - *Keskikerros (`D3–A3`):* piano, urut, sello, baritonilaulu
  - *Yläkerros (`F4–A5`):* soolokitara, viulu, huilu
  - Kun kitara soi korkealla ja laulu matalalla, ne eivät taistele samasta tilasta.
- **Riffi ja laulu:** Säkeistössä laulu voi kulkea tiukasti kitarariffin rytmissä matalammalla (hypnoottinen efekti), ja kertosäkeessä laulu vapautetaan omaksi pitkäksi, leijuvaksi melodiaksi sointumaton päälle.

### 3. Miksaus ja äänen salaiset temput (3D-huone)
- **Leveys (`Pan`):** Pidä **laulu ja basso keskellä (`0`)** ankkureina. Vie piano/sello hieman vasemmalle (`-0.25`) ja kitara hieman oikealle (`+0.22`).
- **Syvyys (`Room send`):** Etualan laulu saa **vähän kaikua (`0.12–0.14`)**, taustan jouset ja urut saavat **enemmän (`0.30–0.36`)** — kuiva kuulostaa läheiseltä, märkä kaukaiselta. Pidä kaikukanavalla `HPF ~180 Hz`, ettei basso kaikuisana muutu puuroksi.
- **Taajuustaskut & Sidechain:** Jos laulu peittyy, **leikkaa säestyssoittimilta `-3.5 dB` alakeskialueelta (`180 Hz`)** ja kytke kitaraan laulun ohjaama sidechain-kompressori.
- **Rauhoittava, syvä baritoni (`deep_baritone_vocal`-preset):**
  - Käytä täysin käsittelemätöntä pehmeää referenssiä (`guidance_scale = 2.05`, `expression_strength = 0.45`).
  - Laske laulun `HPF 75 Hz`:iin (säilyttää rintasyvyyden), jätä `low` koskemattomaksi (`+0.5 dB`) ja nosta vain korkeaa konsonantti-ilmaa (`high +4.5 dB` @ `5.5 kHz`).
- **Aito basso profundo -murina (ilman tekoefektejä!):**
  - Kun annat SVS 2.0:lle käheän referenssin ja lasket laulunuotit oktaavia alemmas **`D2–Bb2` (`73–116 Hz`)** -alueelle (`HPF 55 Hz`), mallin omat äänihuulet alkavat säröytyä ja päristä luonnollisesti — ja käheän äänen rikas yläsävelkampa (`500–6000 Hz`) pitää suomen sanat veitsenterävinä jopa `73 Hz`:ssä!
- **Omat ääninäytteet:** Pudota 4–10 s kuiva `.wav`/`.flac`-äänitys `models/voices/`-kansioon (tai käytä Voices-näkymän **`+ Upload WAV/FLAC`** -nappia). Äänitä ~15–20 cm päästä mikistä; Super Studio normalisoi tason automaattisesti `-1 dBFS`:ään.

### 4. Suomenkielisten lyriikoiden kirjoittaminen
1. **Rytmi ja tavut ensin (*dummy lyrics*):** Kirjoita melodiaan ensin hölynpölyä (`"Tää tättä rää töö töö tö tö röö"`). Se paljastaa heti tarkan tavumäärän ja pitkät/painolliset iskut — sinun ei tarvitse keksiä runoa tyhjästä, vain täyttää valmis tavumuotti.
2. **Yksi konkreettinen ankkurikuva:** Kuuntele riffiä ja kysy: *missä tämä soi, mikä vuorokaudenaika, kylmä vai kuuma?* Konkreettinen kuva (*"kupissa kahvi jo jäähtyy"*, *"kitara itkee kiveen"*) koskettaa 10× enemmän kuin tunteen nimeäminen (*"olen surullinen"*).
3. **Suomen kielen lahjat:**
   - Laita **pitkät vokaalit ja diftongit** (`aa, ää, oo, yö, oi`) pitkille nuoteille (*"soi"*, *"lyö"*, *"pimeään"*, *"koskaan"*).
   - Laita sanan **1. tavu** vahvalle iskulle (1 tai 3), koska suomen paino on aina alussa.
   - Unohda pakolliset loppusoinnut — **alkusointu** (*"kitara itkee kiveen"*, *"kylmä katu"*) kuulostaa suomeksi usein paljon aidommalta.
4. **Säkeistö = lähikuva, Kertosäe = otsikko:** Säkeistössä 2–3 pientä havaintoa ympäriltä; kertosäkeessä biisin iso otsikkolause harvemmilla sanoilla ja pidemmillä nuoteilla. Tarkista 1:1-tavuosuma Super Studion **Syllables**-laskurista ja kuuntele lopuksi aina korvilla, älä silmillä.

---

## Mitä tällä ei vielä pysty tekemään (tietoiset rajat)

> Tämä ei ole työlista eikä lupaus — vaan rehellinen kartta musiikintekotavoista, joita Super Studio ei vielä tue:

- **Samplaus & transientti-slicing (MPC / Hip-Hop / Breakbeat / Found-Sound):** Omaa mikkiäänitystä tai tuotua WAV-klippiä ei voi vielä pilkkoa iskujen mukaan koskettimistolla soitettavaksi sampler-instrumentiksi (pitch-map, reverse, loop-pisteet, time-stretch).
- **Audioklippien muokkaus, venytys & Audio-to-MIDI (Audio Editing / Warp / Pitch Correction):** Äänitettyjä tai tuotuja WAV-raitoja ei voi vielä leikata ja crossfadata suoraan aaltomuodosta, venyttää tempon mukana (*warp markers*), korjata virettä (*Melodyne*-tyyliin), muuntaa hyräilyä/ääntä suoraan `phrase`-nuoteiksi tai erotella valmiista kappaleesta stemmejä.
- **Ei-lineaarinen klippilaukaisin / Live-loopperi (Ableton Session View -tyyli):** Lineaarisen Track-aikajanan rinnalla ei ole klippiruudukkoa, josta voisi laukaista tahdin alussa looppeja päälle/pois lennosta ja nauhoittaa live-jamittelun suoraan sovitukseksi.
- **Parameter Locks, todennäköisyydet & polymetriset stepit (Elektron / Tracker / IDM / Techno):** Step Sequencer ei vielä tue askelkohtaista WASM-nuppien lukitusta (p-locks), iskun todennäköisyyksiä (esim. 40 %) tai eri pituisten silmukoiden polymetristä kiertoa (esim. 5/16-basso 4/4-rumpujen päällä).
- **Vapaa rubato-soitto ilman klikkiä → nuotinnus:** MIDI-nauhoitus olettaa vielä kiinteän tai etukäteen piirretyn tempon; vapaassa rubatossa soitetun pianon automaattinen tahdintunnistus ja nuotintaminen puuttuu vielä.
- **MPE / nuottikohtainen polyfoninen ilmaisu:** Pitch Bend ja Aftertouch toimivat kanavatasolla, eivät vielä nuottikohtaisina polyfonisina liukuina ja paineina kesken soinnun (esim. ROLI Seaboard / LinnStrument / Push 3).
- **Reaaliaikainen sisääntulomonitorointi efektien läpi, Vocoder & kitaravahvistin:** Mikkinauhoitus tallentaa kuivan raa'an oton; laulun/kitaran reaaliaikainen kuuntelu FX-ketjun läpi äänitettäessä, Vocoder (MIDI-soinnut ohjaamassa omaa ääntä) ja sähkökitaran amp/cab-mallinnus puuttuvat vielä.
- **Mikrotonaalisuus & vaihtoehtoiset viritykset:** Nuottiruudukko ja MIDI toimivat kiinteässä 12-sävelisessä tasavirityksessä (12-TET); Scala-viritystiedostot (`.scl`) ja puhdas *Just Intonation* -viritys eivät ole vielä tuettuja.
- **Kuvaan säveltäminen / Video-sync (Film & Game Scoring):** Aikajanalla ei ole vielä synkronoitua videoikkunaa, SMPTE-aikakoodia (`HH:MM:SS:FF`) eikä kuvanleikkausmarkkereita elokuva- ja pelimusiikin ajoittamiseen.
- **Ulkoisten rautasyntikoiden & modulaarien ohjaus (MIDI Out / Clock / CV):** Super Studio kuuntelee MIDI-koskettimistoja sisään, mutta ei vielä lähetä MIDI-nuotteja, MIDI-kelloa tai DC-kytkettyjä CV/Gate-signaaleja ulkoisille syntetisaattoreille, rumpukoneille tai Eurorack-modulaareille.
- **Kolmannen osapuolen pluginit (CLAP / LV2 / VST3) & monikanavainen 3D-tilaääni:** Mikseri toimii omilla efekteillä + Gestate WASM -kaseteilla ja stereona (`L/R`); ulkoisten audiopluginien hostaus ja surround / binauraalinen 3D-miksaus puuttuvat.
- **Live-koodattava generatiivinen esiintyminen & monen soittajan verkkosessio:** `ƒ Lab` tuottaa deterministisiä variaatioita, mutta *TidalCycles / Strudel* -tyylinen reaaliaikainen algoritminen live-koodaus ja usean muusikon samanaikainen verkkosessio (multiplayer jam) eivät kuulu työkaluvalikoimaan.

---

## Projektin kartta

- [CHARTER.md](CHARTER.md) — Tarkoitus, tavoitteet, rajaukset ja sokeat pisteet.
- [WORK.md](WORK.md) — Työjono (`Now` WIP=1, tuleva tiekartta `WRK-029` / `WRK-050`..`WRK-055` / `WRK-007-full` / `WRK-012`..`WRK-013`, tuoreimmat `Done` + arkisto).
- [BUGS.md](BUGS.md) — Numeroidut viat juurisyineen ja verifiointeineen.
- [DECISIONS.md](DECISIONS.md) — Lukitut arkkitehtuuripäätökset (`DEC-NNN`, `Why` + `Rejected`).
- [JOURNAL.md](JOURNAL.md) — Rullaava sessiopäiväkirja (`<= 10` merkintää) ja 3-kysymyksen Kaizen.
- [docs/gates.md](docs/gates.md) — Mekaaniset portit, neuvovat lamput ja sokeat pisteet.
- [docs/learning/](docs/learning/README.md) — Oppimiskirjasto: luova autonomia, oman äänen suojeleminen, vanhojen projektien hyödyntäminen, vähentävä sovittaminen ja B-osat.
- [specs/](specs/) — Rajapintaspeksit toimivine POS/NEG-esimerkkeineen (ml. [WASM-kasettispeksi](specs/013-wasm-gesture-synth-cartridges.md) ja [projektiformaatti & paketointi](specs/042-project-format-compatibility-and-bundle.md)).
- [tools/](tools/) — Rakenteellinen portti (`gate.py`), projektipaketointi (`bundle_project.py`), 1080p-tallennustyökalu (`record_youtube_demo.py`), mallijulkaisu (`publish_models.py`, `publish_loras.py`) ja toistettavat esimerkkibiisigeneraattorit ([tools/songs/](tools/songs/)).
