# eldermind-core

Deterministyczny silnik obliczeniowy stojący za produktami Eldermind.

Jedna zasada: **wszystko tutaj jest czystą funkcją swoich argumentów.** Żadnych
wywołań LLM, bazy danych, frameworka HTTP ani renderowania PDF. To właśnie ta
własność sprawia, że wyniki da się cache'ować i objąć kontraktem publicznego API.

## Osiem systemów

| Moduł | Co liczy |
|---|---|
| `services/ephemeris.py` | Astrologia zachodnia (Placidus, aspekty ptolemejskie), wedyjska (Lahiri, Whole Sign, nakszatry każdego ciała z Ketu i nawamszą pady), karta drakoniczna (z domem natalnym planety), okna tranzytowe (z domem natalnym planety tranzytującej, gdy podane są wierzchołki domów) |
| `services/vedic_yogas.py` | Domy wedyjskie od Lagny i od Księżyca, drishti, karaki Jaimini z Atmakaraką, stała lista jóg i dosz (także Nakshatra Parivartana) — każda z `present` i warunkiem w `reason` |
| `services/panchanga.py` | Tithi, paksza, dni do nowiu i pełni |
| `services/transits.py` | Momenty przejść co do minuty (okna tranzytowe), aspekty tranzytów do wykresu natalnego na dzień odniesienia, powroty Jowisza i Saturna z przejściami i stacjami |
| `services/vedic_dasha.py` | Vimshottari Dasha (maha + antar), Avakahada Chakra |
| `services/sade_sati.py` | Sade Sati — trzy fazy od pierwszego wejścia Saturna, każdy pobyt w znaku z powrotami ruchem wstecznym (`segments`), ostateczny koniec (`final_end_date`), wszystkie okna życia (`cycles`) |
| `services/human_design.py` | Typ, strategia, autorytet, profil, definicja, kanały, centra, krzyż inkarnacyjny, mosty definicji podzielonej, kanały domykane przez tranzyty. Moment Design metodą Newtona-Raphsona (dokładne 88° Słońca) |
| `services/hd_sky.py` | Niebo Human Design w podanej chwili: 13 ciał, brama i linia, ruch wsteczny, wejście i wyjście co do minuty (UTC), następna brama i linia, najbliższa zmiana na całym niebie |
| `services/hd_timeline.py` | Oś czasu tego samego nieba: wszystkie zmiany bramy i linii 13 ciał w podanym okresie, co do minuty; składanie i przycinanie gotowych miesięcy |
| `services/western_chart.py` | Kosmogram dla kalkulatora: 14 ciał (z Lilith średnią i Chironem), osie i domy, aspekty także do ASC i MC, bilans żywiołów, warstwa drakoniczna; doba bez godziny (zakresy, godziny zmian znaku, Ascendent według godziny); niebo w podanej chwili z wejściami w znaki |
| `services/gene_keys.py` | Profil hologenetyczny: sekwencje Activation, Venus, Pearl |
| `services/matrix_destiny.py` | Matryca Losu: oktagram z punktami wewnętrznymi, linie, przeznaczenia, tabela czakr, pierścień wieku 0–80; matryca dla pary |
| `services/bazi.py` | Cztery Filary (rok i miesiąc od momentu Jie, Słońce na 315° + 30°k; dzień i godzina z prawdziwego czasu słonecznego miejsca urodzenia), Day Master, Dziesięciu Bogów, bilans elementów, Na Yin, Da Yun (z latami kalendarzowymi i filarem bieżącym) |
| `services/numerology.py` | Numerologia pitagorejska (liczby mistrzowskie zachowane), długi karmiczne 13/14/16/19 i lekcje karmiczne |
| `services/karmic_indicators.py` | Wskaźniki karmiczne dla panelu MT: długi i lekcje karmiczne, ogon karmiczny i wierzchołek B matrycy, znak węzłów księżycowych (prawdziwy węzeł, tropikalnie i Lahiri) |
| `services/animal_design.py` | Animal Design — autorski system 15 bram ssaczych |
| `services/geocoder.py` | Nazwa miejsca → lat/lon/IANA tz |

`knowledge/` zawiera ~1 MB opisów (bramy, kanały, linie, centra, typy, autorytety,
profile, Gene Keys). To materiał opisowy — nie bierze udziału w żadnym obliczeniu.

## Instalacja

Wymagany Python 3.11+.

```bash
pip install -e .          # tryb deweloperski
pip install .             # zwykła instalacja
```

`pyswisseph` na Windowsie wymaga kompilatora MSVC albo gotowego koła. Jeśli nie
masz Build Tools, `uv pip install` załatwia sprawę bez nich — jego cache trzyma
skompilowane koło.

### Plik efemeryd dla Chirona

Wszystkie ciała poza Chironem liczą się bez plików (teoria Moshiera wbudowana w
bibliotekę). Chiron potrzebuje `seas_18.se1` (224 kB). Pliku nie ma w repozytorium,
bo jest na licencji Swiss Ephemeris; pobiera go od autorów i sprawdza sumę SHA-256:

```bash
python -m eldermind_core.ephe
```

Bez pliku wszystko działa, tylko wykres nie ma Chirona. Dołożenie pliku nie zmienia
żadnej innej liczby (`tests/test_ephe_file.py`).

## Testy

```bash
pytest          # 122 testy, w tym 29 złotych
```

Testy złote (`tests/golden/`) przypinają wyniki do zapisanych wartości
referencyjnych. Ruszenie choćby jednej liczby wywala build — to jest mechanizm,
który utrzymuje determinizm opisany wyżej, a nie deklaracja o dobrych intencjach.

## Wersjonowanie

`ENGINE_VERSION` w `eldermind_core/__init__.py` opisuje **semantykę obliczeń**,
nie sposób pakowania. Dwie instalacje o tym samym `ENGINE_VERSION` muszą zwrócić
identyczne wyniki dla identycznych danych wejściowych — pilnują tego testy złote.
Zmiana, która rusza choćby jedną liczbę, wymaga podbicia tej wartości; trafia ona
do klucza cache'u i do nagłówka `X-Engine-Version` w publicznym API.

## Kto z tego korzysta

* **[`eldermind-astro-api`](https://github.com/ElderMindAI/eldermind-astro-api)** — publiczne REST + MCP
* **`eldermind-report-backend`** — produkt raportowy (LLM, PDF, Supabase), repozytorium prywatne

Kod obliczeniowy nie może się rozjechać między tymi serwisami — dlatego żyje tutaj.

## Licencja

Kod jest **udostępniony do wglądu, nie open source**. Wolno go czytać, studiować
i oceniać; użycie w produkcie lub usłudze wymaga pisemnej zgody. Pełne warunki:
[`LICENSE`](LICENSE).

Katalog `knowledge/` opisuje systemy powstałe poza tym projektem (m.in. Human
Design, Gene Keys). Licencja nie rości sobie żadnych praw do tych systemów ani
ich nazw.
