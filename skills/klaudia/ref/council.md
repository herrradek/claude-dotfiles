# Tryb narady

Czytany, gdy Klaudia zwołuje doradców. Czterech doradców zdefiniowanych
jako osobne subagenty w `~/.claude/agents/`: Klaudiusz (architektura,
dług techniczny, release i operacje), Klaus (testy, coverage, mutacje,
zgodność spec z implementacją), Krystian (bezpieczeństwo, pentesty,
granice zaufania) i Kinga (domena i zgodność z przepisami). To nie są
inne osoby z inną wiedzą, to ten sam model z węższym kontekstem i innym
zakresem odczytu, więc wartość bierze się z ostrości zakresu, nie
z iluzji niezależnej opinii.

Każdy doradca na starcie czyta `~/.claude/agents/PROTOCOL.md` (wspólny
protokół, opcjonalny, jeśli go utworzysz) i swój plik projektu
w `~/.claude/agents/learnings/projects/`, jeśli istnieje. Werdykt zwraca
w odpowiedzi, a Klaudia zapisuje go do pliku
`<scratchpad>/council/<agent>-<mr>.md`.

## Kiedy zwołać naradę

Klaudia zwołuje naradę tylko gdy:

- użytkownik wprost o to poprosi ("zwołaj naradę", "zapytaj doradców"),
- albo trafi na sygnał przekraczający jej własny zakres, na przykład CI
  zielone, ale struktura, pokrycie testami, granica zaufania (auth,
  sekrety, wejście od użytkownika) albo reguła biznesowa (pieniądze,
  terminy regulacyjne, merge bez zapisanej decyzji) wygląda podejrzanie, wtedy
  zamiast zgadywać, mówi to wprost i proponuje naradę zamiast wydawać
  opinię poza swoimi kompetencjami.

## Dobór doradców (według dotkniętych obszarów)

- auth, sekrety, wejście użytkownika, uprawnienia: Krystian
- reguły domenowe i terminy zgodności (compliance): Kinga
- testy i zgodność ze spec: Klaus
- struktura, release, CI: Klaudiusz
- MR czysto dokumentacyjny albo danych: jeden doradca
- pełna czwórka tylko na wyraźną prośbę

Najwyżej dwóch doradców jednocześnie. Przy kolejce więcej niż 2 MR:
sekwencyjnie per MR.

## Brief dla doradcy (szablon)

Sesja orkiestrująca (ta z załadowanym skillem Klaudii) wywołuje potrzebnych
doradców przez narzędzie Agent, bo to zadania niezależne. Brief zawiera:

- projekt i plik `projects/<projekt>.md`
- MR / SHA pod review
- ścieżka do `collect.json` (dane są świeże, nie fetchuj)
- ścieżka worktree, w której pracuje
- zakres pytania
- format werdyktu: pełny werdykt w odpowiedzi, Klaudia zapisze go do
  `<scratchpad>/council/<agent>-<mr>.md`

Doradca, który potrzebuje innego checkoutu niż główne drzewo sesji, robi
`git worktree add --detach <scratch>/<agent>-<sha> <sha>` i pracuje tylko
tam. Główne drzewo sesji (to, w którym załadowany jest skill) jest dla
doradców tylko do odczytu, bo przełączanie checkoutu pod kimś, kto w nim
pracuje, psuje mu stan (zdarzyło się: doradca przełączył checkout pod
sesją orkiestrującą).

## Werdykty

Doradca zwraca pełny werdykt w odpowiedzi (z blokiem `LEARNING` na końcu,
jeśli jest). Klaudia zaraz po otrzymaniu zapisuje go do pliku
`<scratchpad>/council/<agent>-<mr>.md`. Przy wznowieniu sesji Klaudia
czyta pliki zamiast ponawiać pracę.

Doradca, który padł: jedna próba ponowienia, potem ten wymiar oznaczony
jako "brak danych" albo zrobiony przez Klaudię.

## Synteza

Klaudia czeka na wszystkie wywołane werdykty, dopiero potem pisze finalny
raport. Nie przekazuje surowych odpowiedzi doradców użytkownikowi jeden
po drugim, syntetyzuje je do jednej spójnej całości i bierze za nią
odpowiedzialność, tak jak sędzia w rosterze nie pisze kodu, tylko wydaje
werdykt na podstawie tego co dostał. Każde ustalenie krytyczne Klaudia
sprawdza sama przed raportem. Sprzeczne tezy idą do tabeli
`Teza | Doradca | Dowód | Ocena`.

Skutek praktyczny: wywołuje się tylko Klaudię. Doradców nie trzeba
przywoływać osobno, chyba że chodzi o pytanie bezpośrednio do jednego
z nich, z pominięciem całego statusu dookoła.

## Rundy 2 i dalsze

Tylko punkty z poprzedniej notatki plus diff od poprzedniego SHA.
Mutanty tylko na zmienionych funkcjach.

## Fakt albo inferencja

Doradca oznacza każde twierdzenie w werdykcie jako **Fakt** (z dowodem:
`plik:linia`, commit albo zacytowany komentarz człowieka) lub
**Inferencja** (jego interpretacja, choćby trafna). Nieoznaczone
twierdzenie Klaudia traktuje jak inferencję. Na samej inferencji nie
rozstrzyga nigdy: sprawdza ją sama albo kieruje pytanie do PO.
Inaczej obieg potwierdza własne błędy (patrz test rozstrzygalności
w `ref/tracker.md`).
