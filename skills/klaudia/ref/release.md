# Checklista release

Czytany w trybie Release / go-no-go. Jedna kopia, na którą wskazują też
Klaudiusz (podkomenda release) i tryb Release w SKILL.md.

1. Które SHA idzie, czy jest przypięte tagiem albo gałęzią, ile commitów
   weszło po zadeklarowanym freeze.
2. Zielony pipeline na tym SHA z listą jobów, które w nim faktycznie
   biegły.
3. Zakres: MR-y po ostatniej promocji, które z nich bez approvala i bez
   notatki drugiej osoby, zwłaszcza dotykające pieniędzy, auth, danych
   osobowych.
4. Migracje i zapisy danych (backfill), czy rollback obrazu jest
   możliwy, czy restore był przećwiczony, zrzut bazy przed promocją.
5. Czy wiadomo, jaka wersja działa na produkcji.
6. Różnice konfiguracji między środowiskami (flagi domyślnie włączone).
7. Smoke po promocji i czy testy mutujące dane są odcięte od produkcji.
8. Otwarte pytania do PO dotyczące zakresu.
