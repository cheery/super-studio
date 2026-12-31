# Super Studio

**Provenance-First DAW & Super-Instrument 2.0** — kevyt, paikallisesti toimiva sävellysympäristö suomenkieliselle laulusynteesille (`SVS v3`), polyfonisille akustisille studiosoittimille & neurorummuille (`Stem Synth v2`), vapaalle rubato-nuotinnukselle (`MIDI-to-Score v1`), elävälle syntetisaattoriohjaukselle (`Gesture Controller v1`), 39 fysikaaliselle WASM-soittimelle, 14 stereo-WASM-efektille ja läpinäkyvälle DAG-miksaukselle.

> Kaikki mallit ajavat paikallisesti alle **`2.5 GB` VRAM:ssa** (esim. Intel Arc XPU / kuluttaja-GPU / CPU) ilman raskaita 4B-malleja ja ovat ladattavissa Hugging Facesta:
> **[`henrituhola/super-studio-models`](https://huggingface.co/henrituhola/super-studio-models)** (`cc-by-nc-sa-4.0`)

---

## Asennus puhtaalle Linux-koneelle (5 min)

### 1. Järjestelmätyökalut
- **Pakolliset:** `git`, `python3` (`>= 3.10`), **Node.js** (`node` ajaa kaikki 53 WASM-kasettia), `ffmpeg` (MP3/FLAC/video-export & äänituonti), `clang` tai `gcc` (kääntää nolla-GIL C-audiomoottorin automaattisesti) sekä PipeWire/ALSA (`alsa-utils` mikille).
- **Natiivia Vulkan-työpöytästudiota (`--gesso`) varten:** Rust/Cargo + Vulkan-ajurit (ilman Gessoa selainversio `--port 8787` toimii suoraan pelkällä Pythonilla).

```bash
# Ubuntu / Debian -esimerkki
sudo apt install -y git python3 python3-venv nodejs ffmpeg clang alsa-utils

# 1. Kloonaa Super Studio + sisarrepot rinnakkain (kotihakemistoon tai samaan kansioon)
git clone https://github.com/cheery/super-studio.git ~/super-studio
git clone https://github.com/cheery/gestate.git ~/gestate
git clone https://github.com/cheery/gesso.git ~/gesso

# 2. Asenna Python-riippuvuudet
cd ~/super-studio
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[audio]"       # Kevyt CPU-paketti: kaikki 39 WASM-soitinta + 14 WASM-efektiä + MIDI + Mic!
# pip install -e ".[ai]"        # Valinnainen (PyTorch): lisäksi SVS v3 -laulu, Stem Synth v2 & MIDI-to-Score

# 3. Asenna natiivi Gesso-ikkunakirjasto (natiivi --gesso -työpöytästudio)
pip install -e ~/gesso/python   # (rakenna Gesso Rust-binaari ~/gesso-repon ohjeella)

# 4. Lataa mallit & kaikki 53 WASM-kasettia Hugging Facesta (~1.5 GB)
pip install -U huggingface_hub
hf download henrituhola/super-studio-models --local-dir ~/super-studio-models
```

> **Huomio GPU:sta:** Kaikki **39 WASM-soitinta, 14 WASM-efektiä**, Piano Roll, Step Sequencer, Track, Mixer, Live Mic ja MIDI toimivat **100 % CPU:lla ilman PyTorchia tai näytönohjainta**. Jos käytät erillistä PyTorch-ympäristöä (CUDA / Intel Arc XPU), voit osoittaa sen muuttujalla `SUPER_STUDIO_SVS_PYTHON=/polku/pythoniin`.

## Pika-aloitus

```bash
# 1. Käynnistä Super Studion natiivi Vulkan GPU -työpöytästudio (Gesso + nolla-GIL C-audio)
python3 -m ui --project ~/super-studio-projects/oma-biisi --gesso
#    (Tai selainsovellus ilman Gessoa: python3 -m ui --project ~/super-studio-projects/oma-biisi --port 8787)

# 2. Aja komentopohjainen .ss-eräskripti CommandBusilla (1-askeleen Undo)
python3 -m ui.cli --project ~/super-studio-projects/oma-biisi --file biisi.ss

# 3. Generoi 6-kanavaiset 100 Hz ilmaisukäyrät (esim. Gestatelle / CV / MPE)
python3 -m engine.gesture_engine --midi melodia.mid --style bowed_strings --out-prefix /tmp/ctrl

# 4. Tarkista projektien eheys tai paketoi itsenäinen portable-projekti (.zip / assets + wasm)
python3 tools/bundle_project.py --check ~/super-studio-projects/oma-biisi

# 5. Rakenteelliset portit ja offline-yksikkötestit
python3 tools/gate.py && pytest -q tests
```

### Mukana olevat mallit (`~/super-studio-models`)
- **`finnish_svs_v3.pt` (78.9M) + `finnish_svs_flow_expr_v2.pt` (9.4M):** Suomenkielinen Flow-Matching-laulusyntetisaattori, jossa zero-shot-äänikloonaus (4–8 s kuivasta näytteestä), **jatkuva tunne- ja sointiväriohjaus** (*Kuiskaus → Intiimi → Lujaa / Belt* presetit + fraasikohtaiset `vocal.loudness` / `vocal.effort` / `vocal.breathiness` -automaatiokäyrät), luonnollinen vibrato ja **2–6 laulajan SATB-kuoro** (`finnish_svs_v2.pt` edelleen 100 % tuettu).
- **`stem_synth_v2.pt` (58.9M):** Polyfoninen 88 koskettimen MIDI-to-Stem-syntetisaattori **13 kuivalle studiosoittimelle** (`piano`, `electric_piano`, `acoustic_guitar`, `electric_guitar`, `bass`, `violin`, `cello`, `strings`, `woodwind`, `brass`, `organ`, `synth_pad` + oikeilla rumpaleilla koulutetut **akustiset neurorummut `drums`**), **natiivi MPE-liuku/vibrato (`slide`/`vibrato`/`fall` -nuottikuoret)** ja **`✦ Band Context`** (lukitsee soittimen dynamiikan ja atakin Trackin muihin raitoihin; `stem_synth_v1.pt` edelleen tuettu).
- **`midi_to_score_v1.pt` (6.11M, puhdas CPU ~14 ms):** Reaaliaikainen/eräpohjainen **`✦ Smart Rubato`** MIDI-nuotintaja — poimii vapaasta rubato-soitosta tempon, triolit (`1/3`, `2/3`) ja oikean/vasemman käden äänet ilman klikkiä tai GPU-kuormaa.
- **`gesture_controller_v1.pt` (5.75M):** Yleiskäyttöinen MIDI → 6-kanavainen 100 Hz suoritusohjain (`pitch_dev_cents`, `amplitude`, `brightness`, `noisiness`, `onset_impulse`, `voicing`) syntetisaattoreille ja SVS v3:lle.
- **Kannettavat Gestate WASM -kasetit (`models/wasm/` & `models/wasm_fx/`, mukana `~/super-studio-models`-paketissa):** **39** fysikaalisen mallinnuksen `.wasm`-syntetisaattoria (mm. kirkkourut, katedraalikuoro, okariina, huuliharppu, erhu, theremin, Rhodes FM, Stereo Pad, viulu, spiccato-jouset, tuuba, bottleneck, marimba/glockenspiel, Living Drums, chiptune & chip-rummut, pronssi- & monoliittikello, triangeli, Acid 303, Moog Sub, djent-kitara, sotatorvet, stepper-moottori, miekka, vesipisara & whoosh) ja **14** stereo-WASM-efektikasettia (mm. Shimmer Reverb, Spring Tank, Tape Chorus, Leslie Rotary, Resonator Sat, Tape Loop, Tape Memory 5s, Chalk Bow, Vintage Robot, 8-Bit Crush, Posterize, Waterdrop FX, Brass Wah & Micro-Fret) ilman GPU-vaatimusta.

### Keskeiset sävellys- ja tuotantotyökalut (Gesso Desktop Studio)
- **Suomenkieliset lyriikat → 100 % legato -melodia (`✦ Mel` & `♪ Intonoi`):** Kirjoita suomenkieliset sanat ja generoi yhdellä klikkauksella 1:1 tavuihin istuva, sointuihin lukittuva legato-melodia (`Arch`, `Anthem`, `Speech`, `Fall`, `Syncop`) koko fraasiin tai valitulle iskualueelle — tai lukitse rytmi ja intonoi valitut nuotit uudelleen (`lyrics.to_melody` / `lyrics.reintonate`).
- **Yhtenäinen `Track`-näkymä (`Timeline | Roll | Sheet`):** Sovita, miksaa ja kirjoita moniäänistä partituuria suoraan yhdelle Trackille elävillä Draft-klipeillä, haamunuoteilla, tahdikohtaisilla sävellajinvaihdoksilla, tahtilajeilla, tempokartalla ja aaltomuotoleikkauksella (`trim` / `split` / crossfades).
- **Elektron-tyylinen Step Sequencer:** Askelkohtaiset WASM-nuppi-`P-Lock`it, deterministinen iskun todennäköisyys (**`Prob %`**) ja polymetriset rivipituudet (`5/16`, `7/16`…) sekä WASM- että neurorummuille.
- **Mikrotonaalisuus (`.scl` & *Just Intonation*):** 11 sisäänrakennettua viritystä (`Just 5-Limit`, `Pythagorean`, `19/24/31-EDO`, `Bohlen-Pierce`, `Slendro/Pelog`…) ja drag-and-drop Scala `.scl` -tiedostot kaikille 39 WASM-syntikalle ja live-MIDI-soitolle.
- **Sampler & Transientti-Slicer (`sampler_v1`) + Audio-to-MIDI (`♪ → Phrase`):** Pilko mikkiäänitys tai mikä tahansa Take iskujen mukaan soitettavaksi sampleriksi, tai poimi hyräilystä / laulusta puhdas kvantisoitu MIDI-fraasi (`< 1 s` CPU FFT-YIN).
- **Nuottikuoret ("Note Shells") & Fraasiautomaatiot:** Pinottavat `Slide`, `Vibrato`, `Grace`, `Fall`, `Tremolo`, `Volume`, `Swell`, `Accent`, `Staccato` ja `Sustain` -kuoret (myös MIDI `✦ Vel→Vol` -tallennus) sekä fraasin mukana liikkuvat `knob.*`- ja `vocal.*`-automaatiokäyrät (haamunuoteilla ja lyriikoilla käyräeditorissa).

---

## Muistiinpano: Miksi pienet, kuivat ja rajoitetut mallit voittivat 4B-jättiläisen?

Joulukuussa 2026 huomasimme käytännön biisejä tehdessä yllättävän asian: vaikka **58.9M `Stem Synth`** ja **78.9M `SVS v3`** ovat ~60× pienempiä kuin 4B ACE-Step ja niissä on rajatumpi soitin- ja äänipaletti, **niillä tehdyt kappaleet kuulostivat selvästi paremmilta, elävämmiltä ja musiikillisemmilta**. Syy ei ole sattuma, vaan neljä perustavanlaatuista lakia:

1. **Nöyrä studiomuusikko vs. "liian avulias" pop-tuottaja:**
   - Suuri 4B-malli on koulutettu miljoonilla valmiiksi masteroiduilla kaupallisilla kappaleilla. Se ei osaa pysyä syrjässä: se leipoo joka raitaan oman radiokompressionsa, huonekaikunsa, karrikoidut pop-kliseensä ja ylimääräiset särönsä. **Vapaa jättiläinen tuli säveltäjän tielle.**
   - Pienet kuivat mallit tekevät täsmälleen sen, mitä nuotti, foneemi ja mikseri pyytävät — tila, dynamiikka ja maku jäävät ihmiselle.
2. **Tarkka fysiikka voittaa ison arvailun:**
   - 4B yrittää tekstipromptista *arvata* samanaikaisesti tavutuksen, nuottien ajoituksen, instrumentin, huonekaiun ja miksauksen — valtava osa kapasiteetista kuluu arvailuun.
   - Erikoistuneet mallit saavat täsmällisen totuuden (suomen IPA-foneemit + 100 Hz F0 + timbre-käyrät / 88 koskettimen polyfoninen MIDI-rulla + MPE + bändikonteksti), jolloin **koko kapasiteetti menee 100 % elävään sointiin ja fraseeraukseen**.
3. **Kaikki soittimet samassa oikeassa huoneessa:**
   - Kun 4B-mallin 5 eri raitaa pinotaan päällekkäin, jokaisella on valmiiksi *eri* huonekaiku ja *eri* kompressio — ne eivät koskaan sulaudu samaksi bändiksi.
   - Kun jokainen stemmi on aidosti kuiva, Super Studion mikseri voi sijoittaa ne **yhteen yhteiseen konserttisaliin tai katedraaliin**, kaivertaa laululle oman taajuustaskun ja antaa `tail_sec`-jälkisointien hengittää saumattomasti jaksojen yli.
4. **Rajoitteet + 5 sekunnin iteraatio = oikea soitin:**
   - Kun uuden idean kuulee 5 sekunnissa minuutin sijaan, uskaltaa kokeilla rohkeita temppuja (*"entä jos pudotan käheän äänen oktaavia alemmas `D2`:een?"* tai *"kokeillaan tämä kohta kuiskauksesta belttiin!"*). Oikean musiikin laatu ei tule loputtomasta timbre-valikoimasta, vaan siitä, että **soitin tottelee muusikkoa**.

---

## Muusikon kenttäopas Super Studioon

Käytännön oppeja ja temppuja, jotka syntyivät oikeita biisejä (*Yön Kirkas Kaiku*, *Keinotekoinen Blues*, *Ruudun Valossa*, *Revontulten Kammari*, *Varjojen Katedraali*, *Yöjuna Boogie*, *Kesy Kissa*, *Kelkun*, *Musiikki elää*, *Rautajättiläinen*, *Teräksen Laulu*, *DJ-kielto*, *Tuolibodaus-jumppa*, *Kipinä ja Kaiku*) tehdessä.

### 0. Menetelmä muovaa kappaleen — valitse prosessi biisin mukaan
Yksi tärkeimmistä oivalluksista Super Studiota käyttäessä on, että **erilaiset biisinrakennusmenetelmät tuottavat luonnostaan täysin erilaisia kappaleita**. Työtapa ja prosessi kannattaa siis valita suoraan sen mukaan, *millaista* kappaletta haluaa tehdä — ei pakottaa jokaista biisiä samaan kaavaan:

- **Käsin maalattu melodia + veistetty soitin (`Phrase` + WASM-soitin):** Kun aloitat yhdestä viattomasta, omin käsin piirretystä melodiasta ja ruuvaat sille oman fysikaalisen sointivärin (esim. puinen marimba/xylo + helähtävä triangeli kuten *Kelkussa*), kappaleesta syntyy intiimi, satumainen ja melodiasidonnainen.
- **Soinnut + Fraasimaski + sanat edellä (`Chords` + `Mask` + `✦ Mel` / `♪ Intonoi`):** Kun rakennat ensin sointupohjan, kytket Piano Rollin `Mask`-ohjaimen päälle ja luot suoraan 100 % legato -melodian sanoista (`✦ Mel`) tai lukitset oman rytmin ja etsit intonaation (`♪ Intonoi`), musiikki alkaa hengittää suomen kielen ehdoilla.
- **Vapaa soitto / hyräily edellä (`✦ Smart Rubato` & `♪ Audio → Phrase`):** Soita vapaasti MIDI-koskettimistolla ilman klikkiä (`midi_to_score_v1.pt`) tai hyräile mikkiin (`audio.to_phrase`), ja anna Super Studion poimia nuotit ja rytmit suoraan muokattavaksi fraasiksi.
- **Groove, Elektron & proseduraalinen algebra (`Steps` + `Prob %` + `P-Locks` + `ƒ Lab`):** Kun lähdet liikkeelle 1–2 tahdin svengaavasta riffistä, polymetrisistä `5/16`- tai `7/16`-rummuista, `P-Lock`-filtteri-iskuista ja `Follow Chords` -seurannasta, syntyy tiukka, fyysisesti svengaava bändi- tai klubikappale.
- **Vähentävä sovittaminen (huippulooppi → marmorilohkare → veistäminen):** Kun rakennat ensin 8 tahdin täyden Dropin/kertosäkeen, monistat sen koko kappaleen mittaiseksi ja veistät introt, suvannot ja nousut esiin elementtejä poistamalla, syntyy hypnoottinen, yhtenäinen ja jännitteellä leikkivä biisi (katso [docs/learning/03-vahentava-sovittaminen.md](docs/learning/03-vahentava-sovittaminen.md)).
- **Partituuri & moniääninen kontrapunkti (`Track` — `Timeline | Roll | Sheet`):** Kun kirjoitat useampaa raitaa päällekkäin haamunuottien ja moniviivastoisen nuottinäkymän yli (suoraan elävillä Draft-klipeillä ennen lopullista renderöintiä), huomio siirtyy luonnostaan äänten väliseen harmoniaan ja kamarimusiikilliseen vuoropuheluun.

Juuri siksi Super Studio pitää kaikki nämä työtavat saman yhtenäisen DAG-graafin päällä: voit jopa vaihtaa menetelmää kesken saman kappaleen, kun biisin tarina kääntyy uuteen vaiheeseen.

**Ja tärkein kaikista — älä kiirehdi:** Kun rauhoittuu ja antaa kappaleen hengittää omaan tahtiinsa, musiikki tulee lähes itsestään.

### 1. Sävellys ja harmonia: "Basso paljastaa soinnut"
- **Aloita yhdestä riffistä:** Sinun ei tarvitse osata sointuteoriaa etukäteen. Kirjoita ensin yksi mieleenpainuva melodia tai kitarariffi (esim. *Varjojen Katedraalin* 3 tahdin `Doom intro`).
- **Etsi 1 juurisävel per tahti:** Kokeile melodian pisimpien, painokkaimpien iskujen alle yhtä matalaa bassonuottia per tahti (esim. D-mollissa `D → Bb → G → A`). Kun basso ja ylämelodia soivat hyvin yhteen, keskelle jäävät soinnut täyttyvät lähes itsestään.
- **Epäsymmetria on vahvuus:** Älä pakota omintakeista `3 + 7` tahdin riffiä väkisin `4 + 8`:aan, jos se rullaa luontevasti — pienet yllätykset pitävät kuulijan korvat hörölle.

### 2. Sovitus: "Riisu ennen kuin kasvatat"
- **Kontrasti luo voiman:** Jos kaikki soittimet soivat alusta loppuun, korva turtuu 10 sekunnissa.
- **Kertosäkeen salaisuus:** Jos haluat kertosäkeen räjähtävän isoksi, älä nosta sen äänenvoimakkuutta — **ota jokin iso soitin (kuten jouset tai puhaltimet) pois säkeistöstä** ja tuo se sisään vasta kertosäkeessä!
- **Kerrostalo-ajattelu (rekisterit):** Anna jokaiselle soittimelle oma korkeuskerroksensa:
  - *Alakerros (`D2–A2`):* basso (tai basso profundo -laulu)
  - *Keskikerros (`D3–A3`):* piano, urut, sello, baritonilaulu
  - *Yläkerros (`F4–A5`):* soolokitara, MPE-viulu, huilu
  - Kun kitara tai viulu soi korkealla ja laulu matalalla, ne eivät taistele samasta tilasta.
- **Bändikonteksti (`✦ Band Context`):** Renderöi ensin rummut ja sointupohja Trackille, ja renderöi `✦ Band Context` -basso tai -piano vasta niiden jälkeen — niin niiden atakki, dynamiikka ja tilantuntu lukittuvat bändiin.

### 3. Miksaus ja äänen salaiset temput (3D-huone)
- **Leveys (`Pan`):** Pidä **laulu ja basso keskellä (`0`)** ankkureina. Vie piano/sello hieman vasemmalle (`-0.25`) ja kitara/viulu hieman oikealle (`+0.25`).
- **Syvyys (`Room send`):** Etualan laulu saa **vähän kaikua (`0.12–0.20`)**, taustan jouset, kuorohalo ja urut saavat **enemmän (`0.30–0.42`)** — kuiva kuulostaa läheiseltä, märkä kaukaiselta. Pidä kaikukanavalla `HPF ~180 Hz`, ettei basso kaikuisana muutu puuroksi.
- **Taajuustaskut & Sidechain:** Jos laulu peittyy, **leikkaa säestyssoittimilta `-3.5 dB` alakeskialueelta (`180 Hz`)** ja kytke kitaraan laulun ohjaama sidechain-kompressori.
- **SVS v3 -dynamiikka (`Kuiskaus → Intiimi → Lujaa`):** Käytä Voice Editorin valmiita presettejä tai kytke fraasiin `+∿` → `vocal.loudness`, `vocal.effort` ja `vocal.breathiness` -käyrät, jolloin sama laulufraasi kasvaa saumattomasti kuiskauksesta täyteen belttiin!
- **Aito basso profundo -murina (ilman tekoefektejä!):**
  - Kun annat SVS:lle käheän referenssin ja lasket laulunuotit oktaavia alemmas **`D2–Bb2` (`73–116 Hz`)** -alueelle (`HPF 55 Hz`), mallin omat äänihuulet alkavat säröytyä ja päristä luonnollisesti — ja käheän äänen rikas yläsävelkampa (`500–6000 Hz`) pitää suomen sanat veitsenterävinä jopa `73 Hz`:ssä!
- **Omat ääninäytteet:** Pudota 4–10 s kuiva `.wav`/`.flac`-äänitys `models/voices/`-kansioon (tai käytä Voices-näkymän **`+ Upload WAV/FLAC`** -nappia). Äänitä ~15–20 cm päästä mikistä; Super Studio normalisoi tason automaattisesti `-1 dBFS`:ään.

### 4. Suomenkielisten lyriikoiden kirjoittaminen
1. **Kirjoita lauseet yhteen pötköön (legato):** Puhuttu ja laulettu suomi virtaa yhtenä nauhana — älä jätä keinotekoisia taukoja jokaisen tavun väliin, vaan hengitä pilkuissa ja rivinvaihdoissa (`✦ Mel` tekee tämän automaattisesti).
2. **Yksi konkreettinen ankkurikuva:** Kuuntele riffiä ja kysy: *missä tämä soi, mikä vuorokaudenaika, kylmä vai kuuma?* Konkreettinen kuva (*"kupissa kahvi jo jäähtyy"*, *"kitara itkee kiveen"*) koskettaa 10× enemmän kuin tunteen nimeäminen (*"olen surullinen"*).
3. **Suomen kielen lahjat:**
   - Laita **pitkät vokaalit ja diftongit** (`aa, ää, oo, yö, oi`) pitkille nuoteille (*"soi"*, *"lyö"*, *"pimeään"*, *"koskaan"*).
   - Laita sanan **1. tavu** vahvalle iskulle (1 tai 3), koska suomen paino on aina alussa.
   - Unohda pakolliset loppusoinnut — **alkusointu** (*"kitara itkee kiveen"*, *"kylmä katu"*) kuulostaa suomeksi usein paljon aidommalta.
4. **Säkeistö = lähikuva, Kertosäe = otsikko:** Säkeistössä 2–3 pientä havaintoa ympäriltä; kertosäkeessä biisin iso otsikkolause harvemmilla sanoilla ja pidemmillä nuoteilla. Tarkista 1:1-tavuosuma Super Studion **Syllables**-laskurista ja kuuntele lopuksi aina korvilla, älä silmillä.

---

## Mitä tällä ei vielä pysty tekemään (tietoiset rajat)

> Tämä ei ole työlista eikä lupaus — vaan rehellinen kartta musiikintekotavoista, joita Super Studio ei vielä tue:

- **Audio Time-Warp, Melodyne-virekorjaus & Stem-erottelu:** Audioklippien leikkaus, halkaisu ja häivytykset (`WRK-073`), transientti-sampler (`WRK-058`) ja Audio-to-MIDI (`WRK-071`) toimivat jo, mutta valmiin WAV-ääniraidan joustava aikavenytys (*warp markers*), suora äänen vireenkorjaus (*Melodyne*) ja valmiin kappaleen purkaminen stemmeiksi (*Demucs*) puuttuvat.
- **Ei-lineaarinen klippilaukaisin / Live-loopperi (Ableton Session View -tyyli):** Lineaarisen Track-aikajanan rinnalla ei ole klippiruudukkoa, josta voisi laukaista tahdin alussa looppeja päälle/pois lennosta ja nauhoittaa live-jamittelun suoraan sovitukseksi.
- **Ulkoisten MPE-rautakontrollerien suora MIDI-sisääntulo:** `Stem Synth v2` syntetisoi jo natiivit nuottikohtaiset MPE-liu'ut ja vibratot (`slide`/`vibrato`/`fall`), mutta fyysisten MPE-kontrollerien (ROLI Seaboard / LinnStrument / Push 3) monikanavaista MIDI-sisääntuloa ei vielä lueta erillisille per-note-kanaville.
- **Reaaliaikainen sisääntulomonitorointi efektien läpi, Vocoder & kitaravahvistin:** Mikkinauhoitus tallentaa kuivan raa'an oton; laulun/kitaran reaaliaikainen kuuntelu FX-ketjun läpi äänitettäessä, Vocoder (MIDI-soinnut ohjaamassa omaa ääntä) ja sähkökitaran amp/cab-mallinnus puuttuvat vielä.
- **Kuvaan säveltäminen / Video-sync (Film & Game Scoring):** Aikajanalla ei ole vielä synkronoitua videoikkunaa, SMPTE-aikakoodia (`HH:MM:SS:FF`) eikä kuvanleikkausmarkkereita elokuva- ja pelimusiikin ajoittamiseen.
- **Ulkoisten rautasyntikoiden & modulaarien ohjaus (MIDI Out / Clock / CV):** Super Studio kuuntelee MIDI-koskettimistoja ja CC-nuppeja sisään (`WRK-057`), mutta ei vielä lähetä MIDI-nuotteja, MIDI-kelloa tai DC-kytkettyjä CV/Gate-signaaleja ulkoisille syntetisaattoreille tai Eurorack-modulaareille.
- **Kolmannen osapuolen pluginit (CLAP / LV2 / VST3) & monikanavainen 3D-tilaääni:** Mikseri toimii omilla efekteillä + 37 Gestate WASM -kasetilla ja stereona (`L/R`); ulkoisten audiopluginien hostaus (`WRK-048`, vapaaehtoinen) ja surround / binauraalinen 3D-miksaus puuttuvat.
- **Live-koodattava generatiivinen esiintyminen & monen soittajan verkkosessio:** `ƒ Lab` tuottaa deterministisiä variaatioita, mutta *TidalCycles / Strudel* -tyylinen reaaliaikainen algoritminen live-koodaus ja usean muusikon samanaikainen verkkosessio (multiplayer jam) eivät kuulu työkaluvalikoimaan.

---

## Projektin kartta

- [CHARTER.md](CHARTER.md) — Tarkoitus, tavoitteet, rajaukset ja sokeat pisteet.
- [WORK.md](WORK.md) — Työjono (`Now` WIP=1, tuoreimmat `Done` + arkisto).
- [BUGS.md](BUGS.md) — Numeroidut viat juurisyineen ja verifiointeineen (`0` avointa).
- [DECISIONS.md](DECISIONS.md) — Lukitut arkkitehtuuripäätökset (`DEC-001`–`DEC-100`, `Why` + `Rejected`).
- [JOURNAL.md](JOURNAL.md) — Rullaava sessiopäiväkirja (`<= 10` merkintää) ja 3-kysymyksen Kaizen.
- [docs/gates.md](docs/gates.md) — Mekaaniset portit, neuvovat lamput ja sokeat pisteet.
- [docs/learning/](docs/learning/README.md) — Oppimiskirjasto: luova autonomia, oman äänen suojeleminen, vanhojen projektien hyödyntäminen, vähentävä sovittaminen ja B-osat.
- [specs/](specs/) — Rajapintaspeksit toimivine POS/NEG-esimerkkeineen (`SPEC-001`–`SPEC-073`, ml. [WASM-kasettispeksi](specs/013-wasm-gesture-synth-cartridges.md) ja [projektiformaatti & paketointi](specs/042-project-format-compatibility-and-bundle.md)).
- [tools/](tools/) — Rakenteellinen portti (`gate.py`), projektipaketointi (`bundle_project.py`), 1080p-tallennustyökalu (`record_youtube_demo.py`), mallijulkaisu (`publish_models.py`, `publish_loras.py`) ja toistettavat esimerkkibiisigeneraattorit ([tools/songs/](tools/songs/)).
