# 07 — Viimeistely ja masterointi

Masterointi ei ole pelastusoperaatio huonolle miksaukselle, vaan **viimeinen 5 %:n silaus**, joka liimaa valmiin kappaleen yhtenäiseksi, tuo sen miellyttävälle kuuntelutasolle ja varmistaa, että kappale toimii yhtä hyvin kuulokkeissa, kaiuttimissa ja julkaisualustoilla.

> **Muista ennen aloittamista [opas 01](01-luova-autonomia-ja-oma-aani.md):** Älä hio kappaleen persoonallisuutta pois viimeistelyvaiheessa. Jos miksaus kuulostaa jo hyvältä ja elävältä, master-bussi tarvitsee vain *kevyen* kosketuksen!

---

## 1. Master-bussin kolme yksinkertaista palikkaa

Super Studion `Master Bus FX` (`mix_master`) käyttää samaa klassista, läpinäkyvää rakennetta, jolla valtaosa julkaistusta musiikista viimeistellään:

1. **Sub-siivous (`HPF` ~26–30 Hz):** Poistaa kuulumattoman matalan energian, joka muuten kuormittaisi kompressoria ja limiteriä turhaan.
2. **Kevyt liimakompressio (`Comp`):**
   - Mieto suhde (`ratio 1.5–2.2`), rauhallinen hyökkäys (`attack 15–25 ms`, jotta potkun ja virvelin isku pääsee läpi!), luonnollinen palautus (`release 150–220 ms`).
   - Tavoite on vain **1–2 dB** hellävaraista liimaa huippukohdissa — ei litistettyä seinää.
3. **Kattolimiteri (`Limiter`):**
   - Aseta katto **`-1.0 dBTP`** (`ceiling_db: -1.0`), jotta MP3/AAC/YouTube-pakkaus ei koskaan aiheuta digitaalista säröä (*inter-sample peaks*).

---

## 2. Äänenvoimakkuus (LUFS) ja dynamiikan suojelu

- **Suoratoisto- ja YouTube-taso on tyypillisesti `-14 … -12 LUFS`:**
  - Jos pusket kappaleen väkisin `-7 LUFS`:iin, YouTube ja Spotify vain hiljentävät sitä 6–7 dB — ja jäljelle jää litistynyt, väsyttävä dynamiikka ilman droppien iskua.
  - Kun pysyt **`-14 … -12.5 LUFS`** -haarukassa (Super Studion oletus `target_lufs: -14`), rauhallinen B-osa tuntuu oikeasti hiljaisemmalta ja Drop iskee aidosti isompana!
- **Tarkista kontrasti korvalla:** Hyppää suoraan kappaleen hiljaisimmasta kohdasta (Intro / Bridge) kovimpaan kohtaan (Final Drop). Jos molemmat kuulostavat yhtä kovilta, kompressori tai limiteri tekee liikaa töitä.

---

## 3. Rinnakkaiset miksausversiot (`+ Variant`) & albumijulkaisu

Joskus kappaleesta kannattaa tehdä kaksi hieman erilaista versiota — esimerkiksi **pääversio** ja **instrumentaaliversio**, tai **versio ilman tiettyä soolosoitinta** — ilman että kopioit koko projektia kahteen kertaan:

- **Luo variantti Mixerissä (`+ Variant`, `WRK-078`):** Uusi `mix_board` jakaa samat mikserikanavat, mutta muistaa omat kanavakohtaiset mykistykset (**`M`**) ja oman master-ketjun.
- **Viehättävä A/B-tarkistus:** Vertaile päämiksausta ja riisutumpaa varianttia sekunnissa vaihtamalla `MixBoard`-valintaa.
- **Erävienti (`⬇ Export Project` → `Export All`):** Kun olet lisännyt haluamasi Track + MixBoard -yhdistelmät vientilistaan, saat kaikki versiot ulos yhdellä klikkauksella siisteillä, törmäyksettömillä tiedostonimillä (`kappale_master.wav`, `kappale__instrumentaali.wav` jne.).
- **Albumia kootessa:** Kuuntele peräkkäisten kappaleiden loppu ja seuraavan alku yhteen pötköön — varmista, ettei yhden kappaleen kirkkaus tai bassotaso pomppaa oudosti muihin verrattuna.

---

## 4. Julkaisutarkistuslista (10 minuuttia ennen "valmis"-leimaa)

Käy läpi tämä lyhyt lista vasta sitten, kun olet pitänyt vähintään 15 minuutin (tai yön yli) tauon kappaleesta:

- [ ] **Alku ja loppu puhtaat:** Ei napsahduksia alussa, eikä viimeinen kaiku- tai kellohäntä katkea seinään lopussa.
- [ ] **Kuuntele koko kappale alusta loppuun keskeyttämättä (kädet irti hiirestä!):** Kirjoita paperille tai `#project.notes`-muistiinpanoon aikaleimat vain niistä kohdista, jotka aidosti häiritsevät — korjaa vain ne.
- [ ] **Kaksi erilaista kuuntelulähdettä:** Kuuntele sekä pääkuulokkeilla/kaiuttimilla että pienillä kaiuttimilla (esim. läppäri tai puhelin). Kuuluuko basso/melodia yhä pienistäkin kaiuttimista?
- [ ] **Hiljainen volyymi:** Erottuvatko päämelodia, laulun sanat ja rytmin selkäranka myös kuiskausvoimakkuudella?
- [ ] **Nimi ja tunne kohdallaan:** Onko kappaleella nimi, joka tuntuu omalta (eikä geneeriseltä työotsikolta)?
- [ ] **Päätös lopettaa:** Kun lista on käyty kerran läpi, vie master (`WAV` / `MP3` / `Bundle`) ja **julista kappale valmiiksi**. Täydellisyyden loputon jahtaaminen ei tee kappaleesta parempaa — seuraavan kappaleen aloittaminen tekee sinusta paremman muusikon!

---

## 5. 15 minuutin harjoitus: Yhden läpikuuntelun viimeistely

1. Valitse yksi lähes valmis kappaleesi ja vie siitä nykyinen `Bounce` / `Master WAV`.
2. Kuuntele koko tiedosto kerran läpi **katsomatta aikajanaa** ja kirjaa korkeintaan **3 korjauskohtaa** (esim. `"1:42 lead -1.5 dB"`, `"2:15 hännän loppuun +1 tahti tilaa"`).
3. Tee vain nuo 3 muutosta, vie lopullinen master ja sulje projekti hyvällä mielellä — valmista tuli!
