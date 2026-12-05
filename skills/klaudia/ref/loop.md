# Pętla autonomiczna: kontrakt ticka

Uzupełnia pola z `~/.claude/skills/herdr/templates/LOOP.md`. Pętla nie jest włączona,
dopóki użytkownik sam jej nie uruchomi (`loop/README.md`). Czytaj ten plik na początku
każdego ticka i po każdej kompakcji.

| Pole | Wartość |
|---|---|
| Trigger | `python3 loop/precheck.py check` kończy się kodem 0 (budzenie). 10: nic do roboty, zero tokenów, `ScheduleWakeup` 30-60 min. 20: stop, koniec pętli. |
| Done | brak otwartych jednostek w backlogu i brak sygnałów z precheck; wszystko inne trafiło do Newsroomu |
| Verify | po każdej jednostce komenda weryfikacji z briefu (podsumowanie testów, `git diff --stat`, `glab ci status`) |
| Budget | max 3 iteracje na problem; dzienne limity w `~/.config/klaudia/loop.env` (ticki, godziny, brak postępu; domyślne wartości są przykładowe) |
| Stop | plik STOP, przekroczony limit, wyjście poza zakres (push na chronioną gałąź, ustawienia, produkcja, cudze zgłoszenia) |

## Jeden tick (kolejność stała, pierwsza dostępna akcja wygrywa)

1. Policz `stat` plików skilla (klaudia, herdr) względem poprzedniego ticka. Nowsze: przeczytaj ponownie `SKILL.md` i ten plik (po wznowieniu reguły z pamięci bywają nieaktualne).
2. `python3 loop/ledger.py stale --minutes 15`. Każdy otwarty zamiar najpierw weryfikuj w żywym stanie (`glab api`, `git ls-remote`), potem `done` albo ponów. Nigdy nie powtarzaj na ślepo.
3. Zweryfikuj skończone jednostki (`crew.sh status`: `done`, `KILLED`, `NO-REPORT`, `API-ERROR`; wyniki `show.sh` z `[show] exit=`). Własna weryfikacja, potem `crew.sh tidy`.
4. Zmerguj (tylko według reguł scalania z rejestru), wycofaj panel, uruchom następną jednostkę (do limitu piszących agentów, każdy w widocznym panelu).
5. Odczyt CI zrób osobnym krokiem: wynik do pliku, odczyt pliku. Notatkę o CI pisz dopiero w następnym kroku.
6. Każde działanie na zewnątrz (merge, notatka GitLab, etykieta, push) przez ledger: `key`, `check` (done: pomiń), `intent`, akcja, `done`. Klucz = akcja + cel + SHA głowy.
7. Rzeczy tylko dla użytkownika: `newsroom/build.py needs add "<tekst>" --level now|later`, potem następna jednostka bez czekania.
8. Zaktualizuj Newsroom (`build.py build`), dopisz jedną linię do `.work/loop-log.md`, `python3 loop/precheck.py record --progress` (albo `--no-progress`, gdy tick nic nie ruszył), `ScheduleWakeup`.

## Znane pułapki

- Powtórzony błąd API zewnętrznego reviewera: odłóż jednostkę i zapisz powód w Newsroomie. Reszta kolejki idzie dalej.
- Endpoint modelu sprawdzaj prawdziwym, minimalnym żądaniem, nie listą modeli.
- Zewnętrzne API może zwrócić 403: zacytuj dokładny błąd.
- GitLab zwrócił HTML zamiast JSON (logowanie, proxy): zatrzymaj pracę na GitLabie, zacytuj błąd, żadnej częściowej notatki.

## Stop i kill switch

- `touch ~/.config/klaudia/loop.STOP`: precheck zwraca 20, tick kończy bieżącą jednostkę, nie zaczyna nowej i kończy pętlę (`ScheduleWakeup` ze `stop: true`). Wznowienie: usuń plik i uruchom pętlę ponownie.
- Limity: ticki na dzień, godziny od pierwszego ticka, kolejne ticki bez postępu. Przekroczenie = kod 20 i wpis `now` w Newsroomie.
- Pętla nigdy nie merguje poza regułami z rejestru, nie pushuje na chronione gałęzie, nie zmienia ustawień.
