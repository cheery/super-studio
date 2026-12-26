# 05 — Rytmi, groove ja basson suhde rumpuihin

Kaksi täsmälleen samat nuotit sisältävää kappaletta voi tuntua aivan eri maailmoilta: toinen kuulostaa konemaiselta harjoitukselta, toinen saa pään nyökkäämään heti ensimmäisessä tahdissa. Ero syntyy **groovesta** — eli dynamiikasta, mikroajoituksesta ja siitä, miten basso ja rummut jättävät toisilleen tilaa.

---

## 1. Hitaat vs. nopeat tahdit (miksi 78 BPM tuntuu eri tavalla kuin 135 BPM)

Tempo ei ole pelkkä nopeusnumero, vaan se määrää **kuinka paljon ilmaa yksittäisten nuottien välissä on**:

| Tempoalue | Mihin se sopii parhaiten | Mitä korva kuulee |
|---|---|---|
| **70–90 BPM** *(esim. Etanatahti 78 BPM, trip-hop, dub, hidas elektro-funk)* | Kumimaiset analogibassot, leikkisät vastariffit, syvä "head-nod"-nyökyttely | Jokaisen 16-osan välissä on ~170–210 ms ilmaa: suotimen kuplat, haamuvirvelit ja pieni inhimillinen heitto kuuluvat *tarkoituksellisena groovena*. |
| **95–118 BPM** *(funk, midtempo, syntikka-pop, boogie)* | Tanssittava lantio-groove, Rhodes-kompit, tiukat synkoopit | 16-osat rullaavat ketterästi; pieni swing ja synkopoitu potku tekevät liikkeestä vastustamattoman. |
| **124–145 BPM** *(house, tekno, trance, rave)* | Hypnoottinen eteenpäinmeno, pitkät build-upit, energia-aallot | Potku ja basso sulautuvat yhdeksi moottoriksi; tila luodaan kerroksia riisumalla (ks. [opas 03](03-vahentava-sovittaminen.md)). |

> **Hitaiden tahtien sääntö:** Koska perusisku tulee harvakseltaan, pidä **pinta elossa 16-osilla** (hiljainen shaker, dynaaminen hi-hat, pehmeät haamuvirvelit) — mutta älä täytä jokaista iskua bassolla ja potkulla, jotta hengitys ja painovoima säilyvät.

---

## 2. Neljä asiaa, jotka muuttavat "MIDI-ruudukon" oikeaksi grooviksi

### 1. Velocity eli äänenvoimakkuuden hengitys
Jos jokainen hi-hat ja bassonuotti on `vel=100`, rytmi kuulostaa konekivääriltä.
- Rakenna hi-hateille ja shakereille **aalto**: vahva pääisku (`72–84`), kevyt väli-isku (`34–48`), keskivahva takapotku (`56–66`).
- Lisää virvelille **haamuiskuja (*ghost notes*)** hiljaisella velocityllä (`36–48`) esimerkiksi iskujen `1.75` ja `3.75` kohdalle — ne eivät vie huomiota päävirveliltä (`2` ja `4`), mutta saavat koko kompin rullaamaan eteenpäin.

### 2. Swing ja inhimillinen mikroajoitus
- Suora ruudukko on loistava konemusiikissa (kraftwerk/tekno), mutta jo pieni **+0.02–0.03 iskun** viive parittomilla 16-osilla (tai käsin soitettu luonnollinen heitto koskettimistolta) tuo heti lämpöä ja joustoa.
- **Vinkki Super Studiossa:** Älä pakota kaikkea koskettimistolla soitettua kovaan `1/16`-ruudukkoon! Käytä `Off (Raw)`- tai `✦ Smart Rubato` -tilaa, kun haluat säilyttää oman soiton elon (ja `Auto-Split`-toimintoa, kun haluat kalastella ideoita tauoista leikaten).

### 3. Synkopointi ja hiljaisuuden voima
- Päävirveli iskuilla **2 ja 4** (`beat 1.0` ja `3.0`) antaa selkärangan.
- Potku iskuilla **1** ja **3** on vakaa, mutta kun siirrät toisen potkun synkooppiin (esim. `0.75` tai `2.5`), syntyy välitön funk/breakbeat-imu.
- **Tauko ennen droppia:** Puolen iskun tai yhden iskun täydellinen hiljaisuus juuri ennen uutta osiota saa seuraavan tahdin ykkösiskun tuntumaan tuplasti painavammalta.

### 4. Polymetria ja pituusvaihtelu
- Kun hi-hat- tai perkussiorivi onkin `5/16`, `7/16` tai `12/16` pitkä `4/4`-tahdin päällä, kuvio kiertää jatkuvasti uuteen asentoon ilman että sinun tarvitsee käsin piirtää 16 tahtia vaihtelua.

---

## 3. Basson ja potkun yhteispeli (ilman alataajuuspuuroa)

Potku (`Kick`) ja basso jakavat saman `40–110 Hz` kaistan. Jos molemmat pamauttavat yhtä kovaa samaan aikaan samalla taajuudella, lopputulos on mutainen ja master-limiteri pumppaa rumasti. Ratkaise suhde kolmella tekniikalla:

1. **Ajallinen vuoropuhelu (*Call & Response*):**
   - Anna potkun lyödä puhtaasti ykköselle ja sijoita basson isoimmat liikkeet tai synkoopit potkujen *väliin* (tai lyhennä bassonuottia millisekunteja ennen potkua).
2. **Rekisterijako (*Sub vs. Mid-Bass*):**
   - Jos potku on syvä ja pitkä (`808`/sub), pidä basso hieman ylempänä ja kuivempana — tai päinvastoin: tiukka, lyhyt potku (`tight_dry`) antaa tilaa pitkälle, muhkealle Moog/Reese-bassolle.
   - Siivoa toissijaisilta soittimilta (Moog-keskirekisteri, Rhodes, padit, kitarat) turha subi pois **`HPF`-suotimella** (`80–240 Hz`).
3. **Sidechain-kompressio (`SC: #key`):**
   - Kun potku iskee, kompressori nyökkäyttää bassoa tai stereo-padia alas 2–4 dB ja nostaa sen heti takaisin ylös.
   - **Super Studiossa:** Lisää basson tai padin `fx_chain`-ketjuun `comp`-moduuli ja valitse sille **`SC: #drums`** (`sidechain_channel_key="drums"`). Säädä `attack_ms` nopeaksi (`8–12 ms`) ja `release_ms` tempon mukaan (esim. `140–220 ms`), jotta pumppaus hengittää tahdissa.

---

## 4. Groove-työkalut Super Studiossa

- **Elektron Step Sequencer (`Steps`):**
  - Klikkaa rivin oikean/vasemman reunan pituuspilleriä (`16` → `5s` / `7s`) polymetrisiin hi-hat-, shaker- tai perkussioriveihin.
  - Säädä yksittäisten haamuiskujen todennäköisyyttä **`Prob`**-säätimellä (esim. `65 %`), niin 4 tahdin komppi elää orgaanisesti joka kierrolla.
  - Käytä **`P-Lock`**-lukituksia korostamaan tiettyä bassonuottia tai virvelin iskua.
- **Velocity suoraan äänenvoimakkuudeksi (`✦ Vel→Vol`):** Laita `▦ MIDI`-ikkunassa `✦ Vel→Vol` päälle, kun soitat koskettimistolla — saat luonnolliset `volume` Note Shell -dynamiikat myös syntikoille, jotka kompressoivat velocityä muuten tasaiseksi.
- **Rumpusetit + Shaker-kerros:** `gestate_drums_v1` (tiukka runko) + `gestate_shaker_bells_v1` (`studio_maracas`, hiljaa sivulla) antaa hetkessä elävän, kolmiulotteisen rytmipohjan.

---

## 5. 25 minuutin harjoitus: Hidas 80 BPM päänyökyttely-groove

1. Aseta tempo **80 BPM** ja luo 4 tahdin rumpufraasi (`gestate_drums_v1`, `tight_dry`):
   - Potku: `0.0`, `0.75`, `2.0`, `2.5` (toiseen ja neljänteen tahtiin lisäpotku `3.5`).
   - Virveli: `1.0` ja `3.0` (`vel=94`) + haamuiskut `1.75` ja `3.75` (`vel=42`).
   - Hi-hat: 16-osia vaihtelevalla velocityllä (`74 / 36 / 60 / 42`).
2. Soita tai piirrä päälle yksinkertainen 3–4 nuotin basso (`gestate_acid_303_v1` tai `gestate_moog_sub_v1`) niin, että ainakin yksi bassonuotti osuu potkun *väliin*.
3. Lisää `Stereo Pad` pitkillä soinnuilla ja kytke sen kompressoriin **`SC: #drums`**. Kuuntele ero `SC` päällä vs. pois päältä — tunnet heti, miten potku avaa tilan koko kappaleeseen!
