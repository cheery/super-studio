# 09 · Sointugeneraattori ja funktionaalinen harmonia Super Studiossa

> **Tiivistelmä:** Super Studion `♫ Chd` Harmony Studio ei arvo satunnaisia sointuja, vaan mallintaa harmoniaa **elävänä jännite–lepo-kaarena** kaikissa 7 kirkkosävellajissa (*moodissa*). Tässä oppaassa opit ymmärtämään värikoodit, neljä eri sävellystapaa, äänenkuljetuksen (`Smooth VL`), Piano Rollin sävelroolit — ja rakennat lopun harjoituksessa **kokonaisen kappaleen kaikki sointukulut** alusta loppuun.

---

## 1. Miksi funktionaalinen harmonia? (Eikä pelkkä sointulista)

Hyvä sointukulku tuntuu tarinalta: se lähtee liikkeelle, matkustaa, kerää jännitettä, yllättää hetken ja palaa kotiin. Super Studion harmoniakone ([core/harmony.py](../../core/harmony.py)) luokittelee jokaisen soinnun yhteen **viidestä harmonisesta roolista**, jotka näkyvät väreinä suoraan `♫ Chd` -sointukorteissa:

| Väri | Tunnus | Rooli | Mitä se tekee musiikissa? | Esimerkki (C-duuri / D-doorinen) |
|---|---|---|---|---|
| 🔵 Taivaansininen | **`T`** | **Home (Tonic)** | Vakaa koti ja lepopaikka. Tästä on helppo aloittaa ja tänne kappale haluaa laskeutua. | `I` (`C`), `vi` (`Am`) / `i` (`Dm`) |
| 🟢 Smaragdi | **`S`** | **Travel (Subdominant)** | Avara liike pois kotoa. Avaa maisemaa ilman kovaa pakkoa palata heti takaisin. | `IV` (`F`), `ii` (`Dm`) / `VII` (`C`) |
| 🟠 Oranssi | **`D`** | **Tension (Dominant)** | Magneettinen veto ja jännite — haluaa purkautua takaisin kotiin (`T`). | `V` (`G`), `V7` (`G7`) |
| 🩵 Turkoosi | **`M`** | **Modal Color** | **Moodin tunnusväri!** Sointu, joka sisältää valitun moodin ainutlaatuisen "taikasävelen". | D-doorinen: **`IV` (`G`)** ja **`ii` (`Em`)** |
| 🟣 Violetti | **`B`** | **Borrowed** | Lainasointu rinnakkaisesta sävellajista — tuo draamaa, varjoa tai yllättävän käänteen. | `bVI` (`Ab`/`Bb`), lainattu `V7` (`A7`) |

> **Tärkein nyrkkisääntö:** Jos sointukulku kuulostaa "tasaiselta", katso korttien värejä. Pelkkiä sinisiä ja vihreitä (`T`/`S`) kiertävä kulku leijuu rauhallisesti; yksi oranssi (`D`) tai violetti (`B`) tahdin lopussa luo heti eteenpäin vetävän koukun!

---

## 2. Sävellaji = Pohjasävel + Moodi (7 tunnelmaa)

Yläpalkin **`#k`**-valitsin on jaettu kahteen valikkoon: **Pohjasävel** (`C..B`) ja **Moodi** (kaikki 7 kirkkosävellajia). Pelkkä moodin vaihtaminen muuttaa sointugeneraattorin koko "sävellysaivot" ja värittää Piano Rollin uudella tavalla:

| Moodi | Tunnelma | Tunnussävel (`◆ Modal Color`) | Tunnussointu (`M`) |
|---|---|---|---|
| **Major** *(Ionian)* | Valoisa, avoin, klassinen pop/folk | *(perusskaala)* | `I · IV · V · vi` |
| **Minor** *(Aeolian)* | Melankolinen, syvä, draamallinen | *(luonnollinen molli)* | `i · bVI · bVII · iv` |
| **Dorian** | Salaperäinen, lämmin molli kirkkaalla pilkahduksella (funk, synthwave, elokuvamusiikki) | **Suuri seksti (`6`)** *(D-doorisessa `B`)* | **`IV`** (`G` D-mollissa!) ja `ii` |
| **Lydian** | Leijuva, elokuvallinen, unenomainen avaruus | **Ylinouseva kvartti (`#4`)** *(C-lyydisessä `F#`)* | **`II`** (`D` C-duurissa!) |
| **Mixolydian** | Maanläheinen, avoin, eteenpäin rullaava (rock, folk, elektro) | **Pieni septimi (`b7`)** *(G-miksolyydisessä `F`)* | **`bVII`** (`F` G-duurissa!) |
| **Phrygian** | Tumma, jännitteinen, eksottinen ja synkkä (techno, noir, metalli) | **Pieni sekunti (`b2`)** *(E-fryygisessä `F`)* | **`bII`** (`F` E-mollissa!) |
| **Locrian** | Levoton, varjoisa, kokeellinen jännite | **`b2` + `b5`** | `i° · bII · biii` |

---

## 3. Osiot (*Section*) ja maustetaso (*Spice*)

Kun painat **`✦ Gen`** (tai **`✦ Fill`** / **`♪ From Mel`**), kaksi pudotusvalikkoa ohjaa koneen käyttäytymistä:

### Osiotyyppi (*Section*)
- **`Verse` (Säkeistö):** Rauhallinen, tilaa jättävä ja tarinallinen liike. Ei paljasta kaikkia kortteja heti.
- **`Pre-Ch` (Pre-Chorus):** Nouseva jännite — aloittaa usein matkalla (`S`) tai sivusoinnulta ja päättyy vetävään dominanttiin (`D` / `V`), joka työntää kertosäkeeseen.
- **`Chorus` (Kertosäe):** Vahva, laaja ja mieleenpainuva kaari — suosii selkeitä kotisointuja, vahvaa nousua ja moodin tunnusväriä.
- **`Bridge` (B-osa / Silta):** Rikkoo A-osan rutiinin! Välttelee perussointua alussa, kurkistaa sivupoluille tai lainasointuihin ja rakentaa paluun kertosäkeeseen.
- **`No-I Float` (Leijuva):** Välttelee perussointua (`I`/`i`) kokonaan — ihanteellinen ambientiin, introihin, väliosiin ja hypnoottiseen teknoon.
- **`Drone` (Urkupiste / Hypnoottinen):** Pysyttelee tiiviisti kotisoinnun ja yhden moodivärisoinnun heiluriliikkeessä (2–3 soinnun meditatiivinen groove).

### Maustetaso (*Spice*)
- **`Mild` (`0.15`):** Puhtaat, varmat perussoinnut (`I, IV, V, vi`, `i, IV, VII`). Helppo pohja popille ja selkeälle laululle.
- **`Rich` (`0.40`):** *Suositeltu oletus.* Lisää moodin tunnussointuja (`M`), maukkaita septimejä/nooneja (`maj7`, `add9`, `m7`) ja sopivasti liikettä.
- **`Wild` (`0.78`):** Rohkeat lainasoinnut (`Borrowed`, esim. `bVI`, `bII`, sekundaaridominantit `V7/vi`), synkät noir-käänteet ja rikkaat yläsävelet.

---

## 4. Neljä tapaa käyttää `♫ Chd` Harmony Studiota

Avaa yläpalkista **`ƒ Lab`** ja oikealta välilehti **`♫ Chd`**. Jos haluat enemmän tilaa ja isomman tekstin (tai yli 8 tahdin kierron), klikkaa heti oikeasta yläkulmasta **`⇄ Wide`**!

### Tapa A · Top-Down (tyhjästä alkuun)
1. Valitse yläpalkista sävellaji (`#k` Root + Mode).
2. Valitse `♫ Chd`:ssa osio (esim. `Verse`), mauste (`Rich`) ja halutessasi pituus alarivistä (`4`, `8`, `12` tai `16 bars`).
3. Paina **`✦ Gen`** — kone luo toimivan kierron ja soittaa heti ensimmäisen soinnun. Paina **`▶ Hear Progression`** kuullaksesi koko kierron!

### Tapa B · Pitkä kierto pala palalta (`+ Bar` / `− Bar`) & soinnun pituus (`Len: 1b..8b`)
1. Aloita 4 tahdin ytimestä.
2. Paina **`+ Bar`** — kone lisää uuden tahdin perään, **säilyttää kaikki aiemmat sointusi koskemattomina**, täyttää uuden tahdin harmonisesti jatkuvaksi ja soittaa sen heti korvillesi.
3. Voit rakentaa näin jopa **16 soinnun** kiertoja ja säätää **minkä tahansa yksittäisen soinnun pituuden iskuina** valitsemalla kortin ja klikkaamalla **`Len: 1b · 2b · 3b · 4b · 6b · 8b`** (tai kirjoittamalla tekstikenttään esim. `i:3 | IV:1 | VII:2 | V7:2` tai `i:1.5 | IV:2.5`). Näin saat vaivatta 1 beatin etuiskusointuja, 3+1-synkooppeja tai 6–8 beatin pitkiä lepojaksoja!

### Tapa C · Pin & Inpaint (lukitse parhaat, arvo loput)
1. Klikkaa lempisointuasi (esim. tahti 2 `IV`) ja paina selitelaatikon oikeasta reunasta **`☆ Pin Bar`** → muuttuu keltaiseksi **`★ Pinned`** -tähdeksi.
2. Paina **`✦ Fill`** → kone pitää lukitut soinnut täsmälleen paikoillaan ja keksii kaikki muut tahdit niiden ympärille uudelleen!
3. *Pro-vinkki:* Voit myös kirjoittaa tekstikenttään itse jokereita, esim. `i | ? | ? | V7` ja painaa **`✦ Fill`**.

### Tapa D · Bottom-Up: Melodia ensin (`♪ From Mel`) TAI lue omat soinnut (`↓ Read Chords`)
1. **Melodia → Soinnut (`♪ From Mel`):** Jos olet soittanut tai klikannut yksiäänisen melodian, valitse se pudotusvalikosta ja paina **`♪ From Mel`**. Sisäinen **Viterbi-algoritmi** etsii melodiaan parhaiten sopivan ja sujuvasti etenevän sointukulun (`Melody fit %`).
2. **Omat piirretyt/siirrellyt soinnut → Sointukulku (`↓ Read Chords`):** Jos piirsit tai soitit omat soinnut Piano Rollissa (tai muokkasit ja siirtelit sointujen paikkoja ja kestoja), valitse fraasi ja paina **`↓ Read Chords`** — kone tunnistaa jokaisen soinnun nimen (`Dm9`, `C/E`, `Em7b5`, `IV7`…) **sekä tarkan keston iskuina** ja tuo koko kierron takaisin `♫ Chd` -kortteihin!

### Tapa E · Piirrä yksittäinen sointu (Piano Roll `+Chd` tai `♬ Keys`) & siirtele kortteja (`◀` / `▶`)
- **Piano Rollissa:** Maalaa/valitse 2+ nuottia → yläreunaan ilmestyy automaattinen tunnistepilleri (esim. **`♬ Dm9 (i9)`**). Paina **`+Chd`** lisätäksesi soinnun (ja sen keston!) suoraan `♫ Chd` -sointukulkuun, tai **`↻Slot`** korvataksesi valitun kortin!
- **`⇄ Wide`-tilassa (`♬ Keys`):** Klikkaa yläoikealta **`♬ Keys`** → esiin aukeaa klikattava 1.5 oktaavin minikoskettimisto (`C3–G4`), jossa voit klikkailla oman soinnun, kuunnella sen **`▶ Hear`**-napilla ja lisätä sen suoraan **`+ Add Chord`** / **`↻ Replace #N`**!
- **Järjestyksen vaihto (`◀` / `▶`):** Step 2:n **`◀`** ja **`▶`** -napit siirtävät valittua sointukorttia (kestoineen ja `★ Pin`-lukituksineen) vasemmalle tai oikealle.

### Tapa F · Modulaatiot kesken kappaleen (`→ Mod`, Pivot/Dom V7/Parallel/Direct & `◆ Own Key`)
1. Klikkaa **`→ Mod`** (sivupalkin yläreunasta tai Wide-tilasta) → aukeaa violetti modulaatiopalkki.
2. Valitse kohdesävellaji **`→ To:`** (esim. `C dorian` → **`Eb lydian`**) ja katso alapuolelta reaaliaikaiset **yhteiset Pivot-soinnut** (`Shared Pivots: Gm (v→iii) · Bb (VII→V)`).
3. Valitse modulaatiotyyli (**`Pivot`** = yhteinen kääntösointu, **`Dom V7`** = vetävä `ii–V7`-valmistelu, **`Parallel`** = sama pohjasävel & uusi moodi, **`Direct`** = suora nosto) ja paina **`✦ Gen Mod`** — tai aseta modulaatioraja itse valitulle kortille napilla **`→ Set @#N`** (`@Eb_lydian`).
4. Haluatko tehdä kokonaisen B-osan toisessa sävellajissa rikkomatta A-osaa? Klikkaa **`◆ Own Key`** — tällöin `✦ Drop on Board` lukitsee fraasin omaan paikalliseen sävellajiinsa eikä sido sitä `#project.key`:hin! Kaikki modulaatiot kirjoittavat lisäksi **`key_changes`**-merkit automaattisesti, joten Piano Roll vaihtaa asteikkovärityksen juuri modulaatiotahdista eteenpäin.

---

## 5. Korvaavien sointujen (*Substitutes*) värikoodit

Kun klikkaat mitä tahansa sointukorttia (`B1..B16`), kone soittaa sen heti, kertoo isossa `"Why?"`-laatikossa **miksi juuri tämä sointu toimii**, ja tarjoaa alapuolella **6 korvaavaa vaihtoehtoa**. Yksi klikkaus vaihtaa soinnun ja soittaa sen heti!

Värit kertovat yhdellä silmäyksellä, *millaisen muutoksen* vaihto tekee:

| Väri | Tunniste | Mitä tapahtuu kun klikkaat? |
|---|---|---|
| 🔵 **Sininen** | **`Func`** *(Functional)* | **Sama rooli, eri sävy.** Vaihtaa soinnun saman perheen toiseen (esim. `I` ↔ `vi` tai `IV` ↔ `ii`). Kierron rakenne ei hajoa, mutta tunnelma muuttuu (esim. kirkkaammasta kaihoisammaksi). |
| 🩵 **Turkoosi** | **`Modal`** *(Modal Color)* | **Lisää moodin taikaa.** Tuo esiin valitun kirkkosävellajin tunnusvärin (esim. Dorian `IV7`, Lydian `II`, Phrygian `bII`). |
| 🟣 **Violetti** | **`Borrow`** *(Borrowed)* | **Yllättävä lainasointu.** Lainaa soinnun rinnakkaissävellajista (`bVI`, `bVII`, `iv`, `V7`). Loistava tapa luoda kylmät väreet kertosäkeen tai B-osan käännekohdassa. |
| 🟠 **Meripihka** | **`Ext`** *(Extension)* | **Sama perussointu, rikkaampi väri.** Lisää `maj7`, `add9`, `m9`, `sus2` tai `sus4` — pehmentää kulmikasta kolmisointua ilman että bassolinja muuttuu. |

> **Vinkki:** Leveässä **`⇄ Wide`**-tilassa jokaisen korvaavan soinnun kortissa lukee suoraan sanallinen selitys (esim. *`IVadd9 (Gadd9) [Ext] — Adds open 9th sparkle while staying firmly grounded`*).

---

## 6. Äänenkuljetus (*Voicing*) — Miksi `Smooth VL` on oletus?

Alarivistä valitset, *miten sointujen yksittäiset sävelet asetellaan koskettimistolle*:

- **`Smooth VL` (Suositeltu!):** *Minimal-motion voice leading.* Kun sointu vaihtuu, yhteiset sävelet jäävät paikoilleen ja muut liikkuvat lyhintä mahdollista reittiä (1–2 puolisävelaskelta). Kuulostaa heti elävältä pianistilta tai jousisektiolta eikä "hyppivältä MIDI-laatikolta".
- **`Close`:** Tiivis perusmuoto — hyvä yksinkertaisiin pad- tai pop-komppeihin.
- **`Open` / `Drop2`:** Keskimmäinen ääni pudotettu tai avattu leveämmäksi — klassinen jazz-Rhodes- ja jousisointi.
- **`Shell`:** Pelkkä perussävel + terssi + septimi (`1-3-7`) — jättää valtavasti tilaa laululle ja melodialle!
- **`Power`:** Pelkkä kvintti (`1-5`) — rock, techno-stabs, basso.
- **`Spread`:** Laaja orkestraalinen levitys — mahtava kertosäkeen jousiin tai syntikkamattoon.

Kun kierto kuulostaa hyvältä **`▶ Hear Progression`** -napilla, paina **`✦ Drop on Board`** → Super Studio luo aidon **`phrase.chords`**-fraasin (joka muistaa alkuperäisen sointukaavansa ja päivittyy elävästi jos muutat `#k`-sävellajia!) ja pudottaa sen Motif Boardille.

---

## 7. Soinnuista melodiaan: Piano Rollin 5 sävelroolia (`Mask`)

Kun sointufraasi on valmis, palaa **`♪ Phrase`**-näkymään, luo uusi melodiafraasi ja valitse yläpalkin **`Mask:`**-valikosta juuri luomasi sointufraasi. Piano Rollin tausta muuttuu **älykkääksi harmoniakartaksi**, joka erottaa viisi sävelroolia toisistaan:

| Merkki / Väri Piano Rollissa | Rooli | Miten käytät melodiassa? |
|---|---|---|
| 🟢 **Kirkas smaragdi** (vahva kehys) | **Root** (perussävel) | Vahvin ankkuri — täydellinen fraasin lopetukseen ja bassolle. |
| 🟢 **Pehmeä smaragdi** | **Chord Tone** (3. / 5. / 7.) | Turvallinen, kauniisti sointuva sävel vahvoille iskuille (`1` ja `3`). |
| 🩵 **Turkoosi + `◆`** (myös kosketinreunassa) | **Modal Color** | **Moodin timantti!** Jos osut tähän säveleen edes kerran fraasissa, kuulija aistii heti moodin (esim. Dorianin tai Lydianin) taian. |
| 🟠 **Himmeä meripihka + `▲`** | **Tension** (`9 / 11 / 13`) | Asteikon sisäinen, kaunis jännitesävel — täydellinen kulkusäveleksi tai haikeaksi pitkän nuotin väriksi, joka purkautuu viereiseen vihreään sointusäveleen. |
| 🟣 **Violetti merkki `○`** | **Outside** (kromaattinen) | Asteikon ulkopuolinen sävel — käytä tarkoituksella lyhyenä loma-/liukusävelenä tai blues/noir-mausteena! |

---

## 8. Harjoitus (20–30 min): Luo koko kappaleen sointukulut!

Tässä harjoituksessa rakennat alusta loppuun **yhden kokonaisen kappaleen täydellisen harmoniakaaren** (Säkeistö + Pre-Chorus + Kertosäe + B-osa + Outro) ja kuuntelet koko rakenteen yhdellä soitolla.

### Valmistelu (2 min)
1. Avaa **`Proj`** → klikkaa **`✦ Sketch`** (luo puhtaan luonnosprojektin).
2. Aseta yläpalkista tempo **`#bpm 96`** ja sävellaji **`#k D`** + **`Dorian`** *(tai valitse oma suosikkimoodisi!)*.
3. Varmista, että aktiivisena soittimena (Revolverin `Voice`) on pehmeä, polyfoninen soitin — esim. **`Rhodes`** (`gestate_rhodes_v1`) tai **`Grand Piano`**, jotta kuulet soinnut kauniisti.
4. Siirry **`ƒ Lab`** → **`♫ Chd`** → klikkaa oikeasta yläkulmasta **`⇄ Wide`**.

### Osa 1 · Säkeistö (*Verse*, 8 tahtia) — 5 min
1. Valitse **`Verse`** ja **`Rich`**, alarivistä **`Auto`** ja **`Smooth VL`**, **`Oct 3`**.
2. Paina **`✦ Gen`** (saat 4 tahdin rungon) ja kuuntele **`▶ Hear Progression`**.
3. Kasvata kierto 8 tahtiin klikkaamalla **`+ Bar`** neljä kertaa — kuuntele jokaista uutta tahtia korvalla!
4. Klikkaa tahtia, jossa näkyy turkoosi **`IV · G`** (`M` = Dorianin tunnusväri). Lue iso `"Why?"`-selite ja paina **`☆ Pin Bar`** (`★ Pinned`).
5. Kokeile yhtä **meripihkaista (`Ext`)** korvaavaa sointua (esim. `IVadd9` tai `im9`) jonkin tahdin kohdalla kuullaksesi, miten soundi avautuu.
6. Paina **`✦ Drop on Board`** → siirry hetkeksi Outlineriin tai DAG-taululle ja nimeä luotu sointufraasi: **`Verse Chords`** *(klikkaa oikealla → Rename tai komennolla `node.rename`)*.

### Osa 2 · Pre-Chorus (4 tahtia — nosta jännite!) — 4 min
1. Palaa **`ƒ Lab`** → **`♫ Chd`** → **`⇄ Wide`**.
2. Valitse **`Pre-Ch`**, **`Rich`**, alarivistä **`4 bars`**, ja paina **`✦ Gen`**.
3. Klikkaa **viimeistä tahtia (`B4`)**. Katso, onko se jo oranssi (`D`) tai violetti (`B`). Jos ei ole, klikkaa alapuolelta **violetti `V7 (A7) [Borrow]`** — kuuntele kuinka vahvasti se vetää takaisin `Dm`-kotisointuun!
4. Kuuntele **`▶ Hear Progression`** ja paina **`✦ Drop on Board`**. Nimeä fraasi: **`Pre-Chorus Chords`**.

### Osa 3 · Kertosäe (*Chorus*, 8 tahtia — avaa maisema!) — 5 min
1. Palaa **`♫ Chd`** → **`⇄ Wide`**.
2. Valitse **`Chorus`**, **`Rich`**, **`8 bars`**, ja paina **`✦ Gen`**.
3. **Sovitusniksi:** Vaihda alarivistä voicing **`Smooth VL` → `Spread`** (tai nosta **`Oct 3` → `Oct 4`**) — kertosäe kuulostaa heti leveämmältä ja kirkkaammalta kuin säkeistö, vaikka molemmat soisivat samalla soittimella!
4. Klikkaa vähintään yhtä tahtia ja kokeile **sinistä (`Func`)** tai **turkoosia (`Modal`)** korvausta, kunnes kaari tuntuu jäävän soimaan päähän.
5. Kuuntele **`▶ Hear Progression`**, paina **`✦ Drop on Board`** ja nimeä fraasi: **`Chorus Chords`**.

### Osa 4 · B-osa / Silta (*Bridge*, 8 tahtia — riko rutiini!) — 5 min
1. Palaa **`♫ Chd`** → **`⇄ Wide`**.
2. Valitse osiotyypiksi **`Bridge`** (tai **`No-I Float`**) ja mausteeksi **`Wild`** — anna koneen tuoda mukaan rohkeampia lainasointuja!
3. Aseta **`8 bars`**, paina **`✦ Gen`** ja etsi korteista ainakin yksi **violetti (`B` / `Borrowed`)** sointu (esim. `bVI` eli `Bb`, joka tummentaa Dorianin hetkeksi dramaattisesti).
4. Varmista, että **tahti 8 (`B8`)** jää jännitteiseen sointuun (`V7` tai `VII`), jotta paluu viimeiseen kertosäkeeseen tuntuu upealta. *(Muista myös [oppaan 02](02-vanhat-projektit-ja-rakenne.md) B-osan ankkurisääntö: kun sovitat muut raiteet, säilytä yksi tuttu elementti, esim. sama Rhodes-soundi tai shaker!)*
5. Paina **`✦ Drop on Board`** ja nimeä fraasi: **`Bridge Chords`**.

### Osa 5 · Kokoa koko kappale Trackille ja kuuntele kaari! — 5 min
1. Avaa Revolverista **`Track`**, ja pudota luomasi 4 sointufraasia aikajanalle esimerkiksi tähän **48 tahdin** rakenteeseen *(voit halutessasi tehdä `Intro`n ja `Outro`n pelkällä 2 soinnun `Drone`-kierrolla tai kopioimalla `Verse Chords` -fraasin)*:

```text
| Intro (4b) | Verse (8b) | Pre-Ch (4b) | Chorus (8b) | Verse (8b) | Bridge (8b) | Chorus (8b) |
  B1..B4       B5..B12      B13..B16      B17..B24      B25..B32     B33..B40      B41..B48
```

2. Paina **`▶ Play`** ja kuuntele koko kappaleen harmoniakaari silmät kiinni. Arvioi korvakuulolta kolme asiaa:
   - **Säkeistö → Pre-Chorus → Kertosäe:** Kasvaako jännite Pre-Choruksessa ja *aukeaako* kertosäe kun se alkaa?
   - **Säkeistö → Bridge:** Tuntuuko B-osa tuoreelta maisemanvaihdokselta mutta silti samalta kappaleelta?
   - **Bridge → viimeinen Kertosäe:** Tuntuuko kotiinpaluu palkitsevalta? Jos jokin yksittäinen tahti tökkää, avaa se `♫ Chd`:ssa, vaihda yksi korvaava sointu ja paina **`↻ Update Chords`** — kaikki esiintymät päivittyvät!

### Bonus-haaste (+5 min): Kirjoita melodia `Mask`-kartalla tai harmonisoi oma melodia!
- **Suunta 1 (Soinnut → Melodia):** Luo uusi 8 tahdin fraasi `Chorus Melody`, valitse Piano Rollissa **`Mask: Chorus Chords`**, ja klikkaa yksinkertainen melodia vihreille sointusävelille — **paitsi kerran** osu pitkällä nuotilla turkoosille **`◆ Modal Color`** (`B4`) -sävelelle!
- **Suunta 2 (Melodia → Soinnut):** Soita tai klikkaa 4 tahdin melodia, avaa `♫ Chd` → valitse melodia `Melody:`-listasta → paina **`♪ From Mel`** ja katso mitä sointuja Viterbi-algoritmi ehdottaa melodiallesi!

---

## 9. Pikalunttilappu: CommandBus-komennot

Kaikki `♫ Chd` Harmony Studion toiminnot toimivat myös suoraan alareunan komentoriviltä (ja `.ss`-skripteistä):

```text
# Vaihda sävellaji ja moodi
node.set #project.key "D dorian"

# Generoi osion sointukulku (ei vielä luo fraasia, näyttää analyysin)
harmony.generate section=chorus bars=8 spice=0.40 seed=42

# Täytä puuttuvat `?`-tahdit pitäen muut paikoillaan
harmony.inpaint "i | ? | IV | ? | i | ? | ? | V7" section=verse spice=0.40

# Etsi parhaat soinnut olemassa olevalle melodiafraasille (Viterbi)
harmony.from_melody <melody_phrase_id> section=chorus spice=0.40

# Ehdota korvaavia sointuja tiettyyn tahtiin (0-pohjainen indeksi)
harmony.substitute "i | IV | VII | i" 1 spice=0.40

# Generoi moduloiva sointukulku (esim. C dorian -> Eb lydian Pivot-sillalla)
harmony.modulate to="Eb lydian" from="C dorian" style=pivot bars_a=4 bars_b=4

# Luo erillinen sointufraasi omassa paikallisessa sävellajissaan (ei muutu #project.key:n mukana)
phrase.chords "i | IV | VII | v | @Eb_lydian I | II | V | I" key="C dorian" voicing=smooth

# Lue sointukulku & tarkat kestot käsin piirretystä tai MIDI:llä soitetusta fraasista
harmony.read_phrase <chord_phrase_id>

# Luo varsinainen sointufraasi sulavalla äänenkuljetuksella (myös omilla `:beats`-kestoilla!)
phrase.chords "i:3 | IV:1 | VII:2 | V7:2" voicing=smooth octave=3 gate=0.95
```
