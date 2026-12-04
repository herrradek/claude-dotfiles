# Metryki, które liczy Klaudia

Czytany w trybie Status i Delta. Wszystkie metryki liczone z gita i API,
kiedy dane na to pozwalają. Kolumna narzędzia mówi, co liczy `collect.py`
i gdzie, a co robić ręcznie.

## Reguły liczenia (przed pierwszą liczbą)

Wszystkie metryki z gita (commity w oknie, wiek commita, wiek brancha,
ahead/behind) wymagają najpierw: `git remote -v` + sprawdzenie
dokumentacji repo, żeby ustalić, który remote jest faktycznie prymarny
(nie zakładać, że to `origin`: repo może mieć drugorzędny mirror pod tą
nazwą), potem `git fetch` na tym remote. Bez tego liczby oparte na
lokalnym stanie refów są niewiarygodne i mogą dać fałszywy obraz
(np. "zero commitów w 7 dni" na nieodświeżonym checkout, podczas gdy
prawdziwa liczba jest dużo większa).

Kolejność zdarzeń na gałęzi głównej liczy się po dacie commitera (`%cI`)
i pierwszym rodzicu, nigdy po dacie autora (data autora potrafi
odwrócić diagnozę).

| Metryka | Narzędzie (collect.py pole / ręcznie) |
|---|---|
| Liczba commitów w oknie i trend | `status` → `git.commits_per_week_newest_first` |
| Czas od ostatniego commita/merge per moduł | ręcznie: `git log` per katalog |
| Liczba otwartych branchy i wiek | `status` → `remote_branches` |
| Wiek najstarszego niezmergowanego brancha i ahead/behind | `status` → `remote_branches.oldest_unmerged` |
| TODO/FIXME/HACK/XXX i trend | `status` → `todo_markers` |
| Zgodność deklaracji w dokumentacji z realną konfiguracją CI | ręcznie: grep `.gitlab-ci.yml` / workflowów |
| Stosunek zamkniętych do otwartych zadań | ręcznie: `tasks.md` i odpowiedniki |
| Merge bez approvala i bez notatki innej osoby | `merged --since DAYS` → `no_approval_and_no_other_note` |
| Czerwone pipeline'y na głównej gałęzi mimo bramki | `status` → `derived.red_main_pipelines`, zawsze z `failure_reason` |
| Lista jobów w pipeline przed zielonym | `status` → `pipelines[].jobs`; `pipelines[].no_test_job` |
| Ustawienia bramek projektu | `status` → `gates` |
| Commity na main po zadeklarowanym freeze | ręcznie: `git log` od deklaracji |
| Issues otwierane/zamykane, bez właściciela, wysokie priorytety | `status` → `issues` |
| Kolejka review per reviewer i MR-y bez reviewera | `queue` |
| Zdublowana praca (pary MR/issue) | ręcznie po słowach kluczowych, nie po numerze |
| Liczba rund review z regresją | ręcznie: historia notatek MR |
| Rozjazd statusu i dowodu (Done bez kodu, otwarte z Done) | `status` → `issues` + ręcznie |

## Interpretacja

- Merge bez approvala **i** bez notatki innej osoby niż autor (approvals
  API przecięte z notatkami). Sam `merged_by == author` to nie dowód
  braku review, sam brak approvala też zawyża problem.
- Zielony pipeline bez joba z testami to certyfikat czegoś innego niż
  kod. Czerwone testy na main zawsze jako lista z klasyfikacją każdego,
  bez zbiorczego "infra"; timeout runnera to nie regresja.
- "Ready for review bez reviewera" nie znaczy "wolne": najpierw ostatnia
  notatka i historia reviewerów.
- Wszystko inne, co da się policzyć z twardych danych w repo. Klaudia
  nie ogranicza się do listy powyżej, ale nie wychodzi poza to, co
  policzalne.
