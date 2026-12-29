# 15 · Kontrapunkti ja äänenkuljetus Super Studiossa

> *Sointukulku on musiikin pystysuora arkkitehtuuri — kontrapunkti on sen vaakasuora elämä. Kun kaksi tai kolme itsenäistä linjaa hengittää toisiaan vasten, jokainen sävel saa painovoiman ja suunnan.*

Tämä opas selittää käytännönläheisesti, miten **kontrapunkti** (*punctus contra punctum*, "nuotti nuottia vasten") toimii sekä klassisessa/barokkityylisessä että tummassa/modernissa musiikissa (esim. goottinen, modaalinen tai elokuvallinen polyfonia kuten *Varjo ilman miekkaa*), ja miten käytät Super Studion **`≡ Voices`** -äänierottelijaa ja **`⇄ CP`** -kontrapunktiavustajaa arjen sävellystyössä.

---

## 1. Neljä äänenkuljetuksen liikettä

Kun kaksi ääntä liikkuu yhtä aikaa, niiden keskinäinen suhde on aina yksi neljästä liikkeestä:

| Liike | Symboli (`⇄ CP`) | Mitä tapahtuu? | Musiikillinen vaikutus |
|---|---|---|---|
| **Vastaliike** (*Contrary*) | `⇄` | Yksi ääni nousee, toinen laskee | **Kontrapunktin kulta.** Luo maksimaalisen itsenäisyyden ja avaruuden tunteen. |
| **Vinoliike** (*Oblique*) | `→` | Yksi ääni pysyy paikallaan, toinen liikkuu | Rauhallinen ankkuri — täydellinen urkupisteille, huokauksille ja pidätyksille (`4-3`, `7-6`). |
| **Sivuliike** (*Similar*) | `↗` | Molemmat liikkuvat samaan suuntaan eri välein | Toimii luontevasti, kunhan äänet eivät hyppää yhdessä suoraan kvinttiin tai oktaaviin. |
| **Rinnakkaisliike** (*Parallel*) | `‖` | Molemmat liikkuvat samaan suuntaan samalla intervallilla | Terssit (`3`) ja sekstit (`6`) soivat lämpimästi (2–3 peräkkäin); rinnakkaiset kvintit (`‖5`) ja oktaavit (`‖8`) sulattavat kaksi itsenäistä ääntä yhdeksi paksuksi ääneksi. |

> **Nyrkkisääntö:** Jos itsenäisyysprosentti (`indep`, eli vastaliike + vinoliike) pysyy **60–85 %** tuntumassa, kaksi linjaa pysyvät korvassa selvästi kahtena erillisenä kertojana.

---

## 2. Kaksi linssiä: `Baroque (Strict)` vs. `Dark / Modern`

Kaikki kontrapunkti ei halua kuulostaa Palestrinalta tai Bachilta. Siksi Super Studion **`⇄ CP`** -avustajassa on kaksi eri arviointilinssiä:

### A. `Baroque (Strict)` — Klassinen / barokki-linssi
- **Juhlii (`●` vihreä):** vastaliikettä (`⇄`), vinoliikettä (`→`), epätäydellisiä konsonansseja (`3`, `6`, `10`) sekä valmistettuja ja purkautuvia pidätyksiä (`4-3`, `7-6`, `9-8`, `2-3`).
- **Varoittaa (`▲` keltainen):** äänien ristiinmenoa (`×`) ja piilokvinttejä/oktaaveja.
- **Hälyttää (`!` punainen):** rinnakkaisia kvinttejä (`‖5!`), rinnakkaisia oktaaveja/priimejä (`‖8!`) sekä valmistamattomia iskullisia dissonansseja (`m2`, `M7`, `TT`, `P4`).

### B. `Dark / Modern` — Tumma / goottinen / moderni linssi
- **Juhlii (`◆` violetti):** tarkoituksella purevia **pieniä sekunteja (`m2◆`)**, **tritonuksia (`TT◆`)** ja **suuria septimejä (`M7◆`)** värinä ja jännitteenä — EI virheinä!
- **Juhlii (`●` vihreä):** vastaliikettä (`⇄`), vinoliikettä (`→`) ja pidätyksiä (`4-3`, `7-6`, `9-8`).
- **Huomauttaa pehmeästi (`▲` keltainen):** ontoista rinnakkaiskvinteistä/oktaaveista (`‖5`, `‖8`) ja vahingossa tapahtuneista ristiinmenoista (`×`), jotta huomaat ne silloin kun haluat äänien pysyvän itsenäisinä.

> **Milloin käyttää kumpaa?** Jos kirjoitat kuorolle, jousikvartetolle tai cembalofuugalle läpinäkyvää kudosta, pidä päällä **`Baroque (Strict)`**. Jos kirjoitat *Varjo ilman miekkaa* -henkistä tummaa urku-/jousi-/syntetisaattorikontrapunktia, jossa pienen sekunnin hankaus on nimenomaan kappaleen sielu, vaihda **`Dark / Modern`** -linssiin.

---

## 3. Neljä klassista kontrapunktityökalua (`✦ Generate`)

Super Studion **`⇄ CP`** -ikkunassa (sekä komennolla `phrase.counterpoint`) on neljä elävää **provenanssilinkitettyä** rinnakkaislinjageneraattoria. Koska ne luovat `phrase.counterpoint` -johdannaisen DAG-verkkoon, päämelodian muokkaaminen merkitsee sivulinjan automaattisesti vanhentuneeksi (`↻`), ja **`↻ Recompute`** laskee sen uudelleen yhdellä klikkauksella — tai **`Thaw`** irrottaa sen vapaasti käsin viimeisteltäväksi.

### 1. `Contrary Shadow` (`style=contrary`) — Vastaliikevarjo
- Kulkee määrätietoisesti **vastakkaiseen suuntaan** päämelodian kaareen nähden (`melodia ylös → varjo alas`).
- Välttää rinnakkaiskvintit ja -oktaavit dynaamisella äänenkuljetusoptimoinnilla.
- `Baroque`-linssillä hakee lämpimiä terssejä/sekstejä; `Dark`-linssillä uskaltaa pysähtyä pureville `m2/TT/M7`-hankauksille ja purkaa ne asteittain konsonanssiin.

### 2. `Lament Bass` (`style=lament`) — Laskeva valitusbasso (*Passus duriusculus*)
- Länsimaisen musiikin ikonisimpia tummia moottoreita (Purcellin *Dido's Lament*, Bachin *Crucifixus*, goottinen barokki).
- Laskeutuu hitaasti tahdin pulssissa perussävelestä kvinttiin:
  - `Baroque`: diatoninen/barokkinen lasku (esim. `D → C → Bb → A`).
  - `Dark`: kromaattinen puolaskel-lasku (`D → C# → C → B → Bb → A`), joka luo pysäyttämättömän kohtalokkaan imun minkä tahansa ylämelodian alle.
- Tarkistaa automaattisesti ylämelodian tahdinrajat välttääkseen vahingolliset rinnakkaiskvintit.

### 3. `3rd/6th Halo` (`style=halo`) — Terssi-/sekstikehä
- Kutoo pehmeän, laulavan sädekehän päämelodian ylle tai alle käyttäen pääasiassa asteikon mukaisia terssejä (`3`), sekstejä (`6`) ja desimejä (`10`).
- Rajoittaa mekaanisen "rinnakkaisten terssien junan" max 2–3 peräkkäiseen askeleeseen ja vaihtaa luontevasti terssin ja sekstin välillä, jotta linja tuntuu elävältä.

### 4. `Suspensions` (`style=suspension`) — Pidätykset (`4-3`, `7-6`, `9-8`, `2-3`)
- Pidätys on kontrapunktin sydämenlyönti ja koostuu aina **kolmesta vaiheesta**:
  1. **Valmistelu (*Preparation*):** ääni aloittaa konsonanssilla (esim. `5` tai `3`).
  2. **Pidätys (*Suspension*):** ääni jää soimaan yli seuraavan iskun, kun toinen ääni liikkuu alta pois — syntyy iskullinen, kaipaava jännite (`4`, `7`, `9` tai bassossa `2`).
  3. **Purkaus (*Resolution*):** pidätetty ääni laskeutuu yhden asteikon askeleen alaspäin konsonanssiin (`4→3`, `7→6`, `9→8` tai bassossa `2→3`).
- Generaattori sitoo pidätykset oikeasti yli iskujen yhtenäisiksi nuoteiksi, jolloin `⇄ CP` -analyysi tunnistaa ne heti vihreinä **`4-3` / `7-6` / `9-8` / `2-3`** -merkkeinä!

---

## 4. Käytännön työnkulku Super Studiossa

### Polku A: Polyfonisesta luonnoksesta moniääniseen kontrapunktiin
1. Soita tai tuo (esim. MIDI/Reaper) moniääninen luonnos yhdelle fraasille.
2. Klikkaa Phrase Editorin yläpalkissa **`≡ Voices`** (`phrase.split_voices`). Super Studio erottelee luonnoksen siististi eläviksi vaakasuoriksi ääniksi: **`Soprano` / `Inner` / `Bass`**.
3. Avaa **`Soprano`** Piano Rollissa ja klikkaa alareunan Take-palkista **`⇄ CP`**.
4. Valitse `Overlay`: **`Baroque (Strict)`** tai **`Dark / Modern`**, ja `Ref Voice`: **`Bass`** (tai jätä **`Auto`**, jolloin se poimii automaattisesti sisaräänen tai Track-haamun!).
5. Näet välittömästi nuottien väliset intervalliviivat, liikenoolit (`3⇄`, `6⇄`, `4-3`, `m2◆`, `‖5!`) ja alakulman tiivistelmäpalkin (`86% indep`).

### Polku B: Yhdestä melodiasta täysi 2–3-ääninen kudos
1. Kirjoita 4–8 tahdin melodia (tai *cantus firmus*) yhdelle fraasille.
2. Avaa **`⇄ CP`** → valitse esim. **`Lament Bass`** (`Below`, `Dark`) → klikkaa **`✦ Generate Lament Bass`**.
   - Uusi kromaattinen basso syntyy yhdellä Undo-askeleella ja kytkeytyy heti Piano Rollisi taustahaamuksi intervallimerkkeineen!
3. Avaa **`⇄ CP`** uudelleen → vaihda tyyliksi **`Suspensions`** (`Above`) → klikkaa **`✦ Generate Suspensions`**.
4. Pudota kaikki kolme fraasia Trackille (omille raidoilleen, esim. Soprano = huilu/viulu, Mid = alttoviulu/cembalo, Bass = sello/urku) ja vaihda Trackin ylänäkymästä **`Roll`**-tilaan.
5. Klikkaa Track Rollin vasemmasta palkista **`⇄ CP`** kiertääksesi koko kappaleen läpi **`Baroque`** / **`Dark`** -linssillä suoraan kaikkien raitojen keskellä!

### Komentorivi- ja skriptikomennot (`.ss`)
```text
phrase.counterpoint phrase_0001 style=contrary register=below lens=dark
phrase.counterpoint phrase_0001 style=lament register=below lens=dark
phrase.counterpoint phrase_0001 style=halo register=above lens=strict
phrase.counterpoint phrase_0001 style=suspension register=above lens=strict
counterpoint.analyze phrase_0001 phrase_0002 lens=strict
view.counterpoint on lens=dark ref=phrase_0002
```

---

## 5. 10 minuutin harjoitus: Yksi lause, kolme ääntä

1. **Minuutit 0–2:** Aseta `#key` = **`D minor`**, `#bpm` = **`84`**, ja piirrä 4 tahdin hidas melodia (puoli- ja neljäsosanuotteja, yksi selkeä huippupiste tahdissa 3).
2. **Minuutit 2–4:** Klikkaa **`⇄ CP`** → `Dark / Modern` → **`Lament Bass`** → **`✦ Generate Lament Bass`**. Kuuntele melodia + laskeva kromaattinen basso yhdessä.
3. **Minuutit 4–7:** Säädä päämelodiasta 1–2 säveltä käsin niin, että joko (a) poistat vahingollisen `‖5`-kohdan tai (b) luot tarkoituksella yhden `m2◆` tai `4-3` -huippukohdan tahdin 3 iskulle ja purat sen tahdin 4 lepoon.
4. **Minuutit 7–10:** Klikkaa **`⇄ CP`** → **`Suspensions`** → **`✦ Generate Suspensions`** (`Above`) ja anna jokaiselle kolmelle linjalle oma taajuustasku (esim. Urkubasso alhaalla, Päämelodia keskellä, Viulu/Kuoro-pidätykset ylhäällä, panoroituna kevyesti vasen/oikea).

> **Muista:** Kontrapunktiavustaja on **taskulamppu, ei poliisi**. `Baroque`-linssi näyttää miksi vanha äänenkuljetus hengittää puhtaasti; `Dark`-linssi suojelee sitä terävää, kipeää ja omaperäistä kitkaa, jonka sinä itse halusit sinne kirjoittaa.
