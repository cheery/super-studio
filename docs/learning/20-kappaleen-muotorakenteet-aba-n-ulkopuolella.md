# 20 · Kappaleen muotorakenteet ABA:n ulkopuolella (`⊞ Form`)

> **Tavoite:** Tunnistaa milloin kappale ajautuu huomaamatta vanhaan tuttuun `ABA`- tai `ABAB`-kaavaan, ja ottaa käyttöön **9 täysin erilaista muotorakennetta** suoraan Super Studion Track Editorin **`⊞ Form`**-työkalulla ja live-muototunnistimella (`track.apply_form` / `track.analyze_form`).

---

## 1. Miksi käsi tekee aina `ABA`-muodon?

Sama ilmiö, joka tapahtuu mikrotasolla piano rollissa (ruudukko vetää nuotit tasajakoisiksi), tapahtuu myös makrotasolla aikajanalla: kun kopioit 4–8 tahdin aihion eteenpäin, keksit väliin B-osan ja kopioit A-osan loppuun, syntyy kuin itsestään **`A – B – A`** (tai `Intro – A – B – A – Outro`).

`ABA` ei ole huono muoto — se on länsimaisen musiikin klassikko hyvästä syystä. Ongelma syntyy vasta silloin, kun *jokainen* kappale hengittää samalla kellolla ja kuulija arvaa jo 40 sekunnin kohdalla, että kohta palataan alkuun.

Super Studion **Provenance DAG** tuntee jokaisen klipin alkuperän (mitkä fraasit ovat saman juuren muunnelmia, moniko raita soi päällekkäin ja miltä harmonia näyttää). Siksi **`⊞ Form`**-ikkuna (ja `tools/studio_info.py`) pystyy näyttämään reaaliajassa:

- **`! TUTTU MUOTO`** *(esim. `A – B – A` tai `A – B – A – B`)* + konkreettinen vinkki, miten kaavan voi rikkoa juuri tässä kappaleessa.
- **`✓ TUORE MUOTO`** *(esim. `Matka`, `Kaari`, `Bolero / Kasvu`, `Käänteinen riisuminen`, `Sonaatti A×B`, `Passacaglia`, `Rondo`, `Teema & muunnelmat`, `Kollaasi`)*.

---

## 2. Yhdeksän ei-ABA-muotoa ja niiden salaisuus

Jokaisen näistä saat suoraan raidan yläreunan markkereiksi klikkaamalla Track Editorissa **`⊞ Form`** (tai komennolla `track.apply_form track_song <muoto> scale=short|medium|epic` — yhdellä `Undo`-askeleella, koskematta yhteenkään klippiin!):

| Muoto (`form_id`) | Kaava | Miten jännite syntyy? | Paras Super Studio -kombo |
|---|---|---|---|
| **Matka** (`through_composed`) | `A → B → C → D` | Ei palata koskaan alkuun — jokainen osa kasvaa edellisen viimeisestä motiivista tai soinnusta. | Ota edellisen osan viimeinen 2 tahtia `✂ Cut`:lla ja johda siitä seuraava maailma. |
| **Teema & muunnelmat** (`variations`) | `A → A¹ → A² → A³ → A⁴` | Sama ydinmotiivi, mutta joka kierros vaihtaa tahtilajin, moodin, tekstuurin tai soittimen. | Rakenna live-DAG-ketjuja yhdestä fraasista (`Transpose`, `Apply Rhythm`, `Counterpoint`, `Scale Time`, `∿ Draw` + `≡ Voices`). |
| **Kaari / Bartók Arch** (`arch`) | `A – B – C – B' – A'` | Peilirakenne: keskiosa `C` on kappaleen silmä, jälkipuolisko purkaa reitin takaperin muuttuneena. | Anna `C`-osalle oma harmoniaikkuna (`opas 18`) ja palauta `B'` / `A'` riisutumpana tai eri soittimella. |
| **Bolero / Post-Rock Kasvu** (`crescendo`) | `I → II → III → IV → Tuhka` | Ei osavaihtoja — hidas, hypnoottinen kerrostaminen huippuun + äkillinen hiljainen loppuhuokaus. | Lisää yksi raita kerrallaan 8 tahdin välein, avaa `Studio Room` / `cutoff`-automaatiota ja katkaise lopussa 2 iskun hiljaisuudella (`[2 bt ▼] [+→]`) pelkkään kaikuun. |
| **Käänteinen riisuminen** (`reverse_strip`) | `Huippu → Purku → Varjo → 1` | Alkaa heti maksimista ilman introa ja riisuu instrumentteja pois kunnes jää vain yksi paljas ääni. | Kopioi täysi huippukohta alkuun (`B1`) ja muteta/poista kerros kerrallaan (`opas 03` vähentävä sovitus äärimmilleen!). |
| **Sonaatti / A×B Törmäys** (`sonata_collision`) | `A → B → A×B → Kooda` | Kaksi täysin eri maailmaa esitellään erikseen, sitten ne törmäytetään soimaan *päällekkäin*! | Pidä `A` ja `B` eri taajuustaskuissa (esim. matala + korkea) tai eri puolilla stereokuvaa, jotta `A×B`-törmäys soi kirkkaana. |
| **Passacaglia / Ostinato** (`passacaglia`) | `Pohja + I → II → III → IV` | Yksi 4–8 tahdin bassokierto/sointukierto pysyy muuttumattomana pohjalla, yläkerta vaihtuu alati. | Lukitse pohjalle yksi `♫ Chd`- tai basso-ostinato, ja maalaa päälle `∿ Draw`:lla joka kierrokselle eri soitin (`Mask` / `Mask+`). |
| **Rondo** (`rondo`) | `A – B – A – C – A – D` | Lyhyt tuttu "ovi" (`A`, vain 4 tahtia) palaa, mutta sen takaa aukeaa joka kerta täysin eri huone. | Pidä `A` lyhyenä ja iskevänä; tee `B`:stä, `C`:stä ja `D`:stä rohkeasti eri genrejä tai tempoja. |
| **Kollaasi / Sviitti** (`collage_suite`) | `1 \| 2 \| 3 \| 1' \| Loppu` | Äkkileikkaukset kontrastisten kohtausten välillä (esim. *Järjen hetki*, Frank Zappa, *Paranoid Android*). | Käytä **1–2 iskun täydellisiä hiljaisuuksia** (`[2 bt ▼] [+→]`) kohtausten saumoissa — äkkikatko on koominen ja elokuvallinen ase. |

---

## 3. Kolme nopeaa tapaa rikkoa tuttu `ABA` kesken biisin

Jos `⊞ Form` vilauttaa kesken sävellyksen merkin **`! TUTTU MUOTO (A – B – A)`**, et tarvitse uutta biisiä — yksi näistä kolmesta tempusta riittää muuttamaan koko kaaren:

1. **Vaihda toinen `A` → `C`:ksi (*Matka*):** Sen sijaan että kopioit alun takaisin `B`:n jälkeen, ota `B`:n viimeinen sointu uuden osan ensimmäiseksi soinnuksi ja jatka eteenpäin.
2. **Törmäytä `A` ja `B` (*Sonaatti*):** Vedä `B`:n melodia tai rytmi soimaan *samaan aikaan* lopun `A`:n päälle (tarkista `⇄ CP` -kontrapunkti tai panoroi toinen vasemmalle, toinen oikealle!).
3. **Käännä loppu riisumiseksi (*Tuhka*):** Katkaise viimeinen `A` kesken 2 iskun hiljaisuudella ja jätä loppuun vain yksi yksinäinen soitin + pitkä kaiku.

---

## 4. 10 minuutin harjoitus: "Yksi nopanheitto"

1. Avaa tyhjä projekti ja mene **Track**-näkymään.
2. Klikkaa otsikkoriviltä **`⊞ Form`**, valitse **`Short (~1:30)`** ja paina **`✦ Rnd Form`**.
3. Noudata markkereiden vihjeitä (esim. `I · Maksimi → II · Purku → III · Varjo → IV · Yksi ääni`) *yhden kerran täysin kurinalaisesti* — älä kopioi osaa takaisin alkuun, jos sapluuna ei sitä pyydä.
4. Avaa lopuksi **`⊞ Form`** uudelleen ja katso, mitä live-muototunnistin ja tiheyskaari näyttävät!
