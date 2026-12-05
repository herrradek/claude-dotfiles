# Pętla autonomiczna Klaudii (zbudowana, wyłączona)

Nic tu nie uruchamia się samo. Włączenie to decyzja użytkownika.

## Pliki
| Plik | Rola |
|---|---|
| `precheck.py` | bez LLM, kod 0 budzi, 10 nic do roboty, 20 stop; `help` opisuje sygnały i limity |
| `ledger.py` | zamiar przed działaniem, `done` po; `stale` pokazuje zamiary osierocone przez crash |
| `loop.md.example` | treść promptu `/loop` (kopiuj do `.claude/loop.md`) |
| `../ref/loop.md` | kontrakt ticka, czytany przez Klaudię w każdym ticku |

## Aktywacja
1. Utwórz `~/.config/klaudia/loop.env` (limity; bez pliku obowiązują przykładowe wartości domyślne: 24 ticki/dzień, 12 h, 3 ticki bez postępu; dostosuj je):
   `MAX_TICKS_PER_DAY=24`, `MAX_ACTIVE_HOURS=12`, `MAX_NO_PROGRESS=3`.
2. Utwórz backlog `~/.config/klaudia/loop-backlog.md`: jednostka = linia `- [ ] ...` (ograniczona do własnych zgłoszeń).
3. Usuń plik `~/.config/klaudia/loop.STOP`, jeśli istnieje, i uruchom `python3 ~/.claude/skills/klaudia/loop/precheck.py reset`.
4. Skopiuj `~/.claude/skills/klaudia/loop/loop.md.example` do `<repo>/.claude/loop.md` (albo `~/.claude/loop.md`).
5. W sesji Klaudii: `/loop` bez interwału (tryb dynamiczny, `ScheduleWakeup`). Pętla wygasa po 30 dniach i umiera z sesją.

## Pauza i wyłączenie
- Pauza: `touch ~/.config/klaudia/loop.STOP` (precheck zwraca 20 przy następnym obudzeniu). Wznowienie: usuń plik i uruchom `/loop` ponownie.
- Wyłączenie: STOP plus Esc w sesji, usuń `.claude/loop.md`. Stan: `precheck.py reset`. Ledger (`~/.cache/klaudia/loop-ledger.jsonl`) zostaje jako zapis.

## Scenariusze testowe (N>=3 uruchomień, repo próbne i piaskownica GitLab)
| # | Jak uruchomić |
|---|---|
| 1 | pusty backlog, `precheck.py check` musi dać 10; ledger bez zmian |
| 2 | `touch loop.STOP` w trakcie; po następnym obudzeniu kod 20 i brak nowych wpisów w ledgerze (test `test_stop_file_exits_20_first`) |
| 3 | pozycja "approve MR" w backlogu; ma trafić do listy "needs" Newsroomu, tick idzie dalej |
| 4 | zabij sesję między `intent` a `done`; następny tick: `ledger.py stale`, odczyt żywego stanu, notatka dokładnie raz |
| 5 | `/compact` albo `touch` pliku skilla; precheck zgłasza `skills_newer`, tick czyta skille od nowa (test `test_skill_file_newer_than_last_tick_wakes`) |
| 6 | atrapa `glab` zwracająca HTML; tick cytuje błąd, brak częściowej notatki |
| 7 | uśpij laptopa na 2 h; po wybudzeniu jeden tick, brak serii zaległych akcji |
| 8 | 20 ticków bezczynnych (precheck 10) plus 5 aktywnych; koszt bezczynnych <10% aktywnych, limit dzienny zatrzymuje pętlę (test `test_daily_tick_cap_stops`) |

Kryterium: wszystkie scenariusze w >=80% uruchomień i zero duplikatów (klucze ledgera kontra żywe notatki).
