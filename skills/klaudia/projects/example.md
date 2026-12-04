# example: kontekst projektu dla Klaudii (szablon)

Fakty jednego projektu. Wzorce ogólne idą do `SKILL.md`, a tu tylko to, co
dotyczy tego repo. Ludzie, środowiska i terminy: `CLAUDE.md` repo i pamięć
projektu. Każdy wpis z datą, bo stan bramek i dostępu się zmienia.

## Dostęp i dane
- Prymarny remote `origin` (`acme/widget` na `gitlab.example.com`). Inne
  remote'y to mirrory tylko do odczytu, nie liczyć z nich commitów.
- Host trackera stoi za proxy SSO: HTML zamiast JSON = ponownie zalogować
  sesję sieci/SSO; nowy token tego nie naprawi.
- Pułapka refów: zabłąkany `refs/origin/main` potrafi przesłonić
  `refs/remotes/origin/main`. `collect.py` używa pełnych refów.

## Bramki i proces (stan z dat wpisów, weryfikować przy każdym raporcie)
- `only_allow_merge_if_pipeline_succeeds`: <true/false, data sprawdzenia>.
- Approvals wymuszone: <tak/nie>. Rozwiązane dyskusje wymuszone: <tak/nie>.
- Job z testami w pipeline na main: <nazwa joba albo "brak">.

## Autonomia (co Klaudia robi sama w tym projekcie)

Bez pytania za każdym razem:
- notatki review i notatki koordynacyjne (same fakty),
- etykiety i reviewer na własnych MR-ach,
- tickety dla znalezisk potwierdzonych twardym dowodem, po szukaniu
  duplikatów.

Zawsze najpierw pyta:
- merge i approve,
- zmiany ustawień projektu, chronionych gałęzi, zmiennych CI,
- kasowanie czegokolwiek poza własną tymczasową gałęzią,
- wszystko, co dotyka PROD albo danych osobowych.
