# 10 · Motiivi, kantava harmonia ja hengittävä orkestrointi

> Koottu suoraan käytännön sävellysharjoituksista (*Tähtipölykanjoni* ja *Robottipreeria*, 2026-12-27) — oppeja siitä, miten harmonia kantaa melodiaa, miksi vähemmän melodiaa kuulostaa usein suuremmalta ja miten elokuvamainen "Morricone avaruudessa" -tuntu syntyy.

---

## 1. Harmonia on painovoima — se kantaa vaikka melodia haahuilisi

Kun kappaleessa on selkeä sointukulku ja moodi (esim. `E Phrygian → D Dorian`), harmonia toimii **maaperänä ja painovoimana**:
- Vaikka melodia olisi vapaasti haahuileva tai osin sattumanvarainen, vahva harmonia pitää kuulijan kyydissä ja antaa jokaiselle sävelelle sävyn.
- **Aloita kotisoinnulla, kun haluat selkeän suunnan:** Jos kappale alkaa suoraan värisoinnuilla (esim. `II | vii` ilman kotia `i`), korva ei vielä tiedä missä "koti" on — jo pelkkä 1. tahdin ankkurointi kotisointuun (`i`) lukitsee moodin painovoiman välittömästi.

## 2. Yhden 3–4 nuotin motiivin supervoima

Sattumanvaraisen ja *unohtumattoman* melodian välinen ero ei ole nuottien määrä, vaan **toisto muuttuvassa harmoniassa**:
- Valitse vain **yksi lyhyt 3–4 nuotin motiivi** (esim. *Robottipreerian* `Motif A`: **`E – G – F – E`** — koti, pieni terssi ylös, Phrygianin `b2`-jännite, puolisävelaskel takaisin kotiin).
- **Pidä motiivin rytmi ja muoto samana, mutta vaihda sointu alla:**
  - `i` (`Em`) päällä: `E – G – F – E` *(tumma koti)*
  - `II` (`F`) päällä: `F – A – G – F` *(aavikon kuumuus)*
  - `I` (`E`-duuri, Picardy!) päällä: `E – G# – F – E` *(espanjalainen tuli!)*
  - `D Dorian` -sillassa (`Dm → G`): sama rytmi nousee `D – F – G – B` *(avara auringonlasku!)*
- Korva kokee motiivin paluun heti tarkoituksellisena ja syvällisenä, vaikka sävelmateriaali on äärimmäisen yksinkertaista.

## 3. Kun kuoro tai rikas matto tuo harmonian esiin, jatkuvaa melodiaa ei tarvita

Yksi orkestroinnin suurimmista vapauttavista oivalluksista:
- **Kuoro (varsinkin `♫ Chd`:n `Smooth VL` -äänikuljetuksella) on jo itsessään "hiljainen melodia".** Sen ylin ääni liukuu pehmeästi soinnusta toiseen ja täyttää harmonisen tarinan.
- Päälle ei tarvitse täyttää jokaista tahtia soolonuoteilla. Päinvastoin: **2–4 tahdin rohkeat tauot** antavat harmonian hengittää, ja kun pääinstrumentti (Theremin, Viulu, Dobro) palaa tauon jälkeen, jokainen nuotti tuntuu kymmenen kertaa koskettavammalta.
- Hyvä nyrkkisääntö: jos kappale tuntuu "puuroiselta", kokeile ensin **poistaa tai hiljentää puolet nuoteista** ennen kuin alat kääntää ekvalisaattoria!

## 4. Raskaat keskialueen soittimet peräkkäin — ei päällekkäin

Kaksi leveää keskialueen soitinta (kuten **Cathedral Choir** + **Djent-kitara** tai täysi **Rhodes-sointumatto** + **248 nuotin 1/16-arpeggio**) syövät toisensa päällekkäin soitettuina:
- **Peräkkäin ne ovat dynamiikkakultaa:** Esim. `b = 0..32` harras Kuoro → `b = 32..64` murskaava Djent-riffi luo valtavan kontrastin ilman yhtään taajuusriitaa (*Tähtipölykanjoni*).
- **Kun ne kohtaavat huipennuksessa**, erottele ne kolmella työkalulla:
  1. **Stereopanorointi vastakkain** (esim. Viulu `-0.18` / Theremin `+0.26`, Rhodes `-0.32` / Kuoro `+0.30`).
  2. **Keskialueen koverrus (`EQ3 mid`)** taustasoittimelta (`-2.5 .. -4.0 dB`).
  3. **Sidechain-ducking (`SC`)** sooloäänestä taustaan (esim. `Violin → Djent` tai `Theremin → Choir`), niin tausta väistää automaattisesti pari desibeliä vain silloin kun soolo soi!

## 5. "Morricone-ilmiö" — kaksikerroksinen tempo & maltillinen lopetus

Miksi *Tähtipölykanjoni* ja *Robottipreeria* kuulostavat elokuvamaiselta spagettiwesterniltä avaruudessa?
1. **Kaksikerroksinen tempo:** Taustalla kulkee keskinopea, sykkivä maisema (munniharppu, rimshot-laukka, stepperi tai hiljainen arpeggio), mutta päämelodia (Theremin, Viulu, Kuoro) etenee sen päällä **rauhallisilla, pitkillä kaarilla**. Se yhdistää liikkeen ja rauhan yhtä aikaa.
2. **Maltillinen lopetus (ei töksähdystä seinään):**
   - Pura rytmi portaittain ennen loppua: `1/16 → 1/8 → 1/4 → 1/2 → yksittäiset pitkät kellot`.
   - Lisää loppuun **`lane_auto`-raidalle `master.bpm`-käyrä (`Ritardando`)** — Super Studion `TempoMap` jarruttaa kaikki WASM-soittimet yhdessä luonnollisesti hiljaisuuteen. *(Ja jopa lyhyt nopeutus huipennuksessa ennen pitkää hidastusta toimii upeana draaman kaarena!)*

## 6. Milloin kappale kannattaa jättää rauhaan

Kun kappaleessa on oma, tunnistettava henki ja tunnelma, **anna sen elää omana itsenään** sen sijaan, että hioisit siitä kaiken roson pois. Jokainen valmis kappale on oman päivänsä löytö — ota siitä opittu oivallus mukaan suoraan seuraavaan biisiin!

---

## Super Studio -työkalut tämän oppaan soveltamiseen

- **`✎ Paint` (`B`) + Fraasimaski `Lock`:** Vedä vasemmalta oikealle maalataksesi yhtenäisiä nuotteja, jotka katkeavat automaattisesti maskin aukkoihin — täydellinen tapa luonnostella motiiveja ja hengittäviä melodioita sointukulun päälle.
- **Piano Rollin pystyskrollauspalkki + nuottitutka:** Näet oikeasta reunasta yhdellä silmäyksellä missä oktaaveissa nuotit elävät ja voit raahata/klikata suoraan niihin.
- **7-moodin `Key→#key`:** Tunnistaa nyt `Major`/`Minor`-sävellajien lisäksi aidot `Dorian`, `Phrygian`, `Lydian`, `Mixolydian` ja `Locrian` -melodiat sekä sointukulut.
- **A/B-miksaus (`+ Variant` / erillinen `mix_board`):** Kun haluat kokeilla rohkeampaa miksausta (panorointi, EQ, sidechain), tee uusi mikseripöytä rinnalle ja jätä alkuperäinen koskemattomaksi 1-klikkauksen vertailuun.
