# Parkivo — System mikrousługowy

Parkivo to system zarządzania parkingiem z [panelem w przeglądarce](http://127.0.0.1:8080/). Obsługuje parkingi i miejsca, rezerwacje, wjazdy, wyjazdy, wycenę i rejestrowanie płatności. System składa się z czterech mikrousług FastAPI, Eureki, bramki Spring Cloud Gateway, Redisa i RabbitMQ, uruchamianych razem przez Docker Compose.

Szczegółowy przebieg prac nad etapami LAB1–LAB6 (decyzje, kroki, zrzuty, wcześniejsze wersje instrukcji) opisano w [docs/historia-labow.md](docs/historia-labow.md).

## Spis treści

1. [Autorzy i podział odpowiedzialności](#1-autorzy-i-podział-odpowiedzialności)
2. [Opis domeny biznesowej i granice kontekstów (DDD)](#2-opis-domeny-biznesowej-i-granice-kontekstów-ddd)
3. [Architektura systemu i konfiguracja kontenerowa (LAB1–LAB6)](#3-architektura-systemu-i-konfiguracja-kontenerowa-lab1lab6)
4. [Kontrakty komunikacji synchronicznej (API Gateway + REST + Eureka)](#4-kontrakty-komunikacji-synchronicznej-api-gateway--rest--eureka)
5. [Kontrakty komunikacji asynchronicznej (RabbitMQ + Saga)](#5-kontrakty-komunikacji-asynchronicznej-rabbitmq--saga)
6. [Instrukcja uruchomienia, testowania i zatrzymania systemu](#6-instrukcja-uruchomienia-testowania-i-zatrzymania-systemu)
7. [Wyniki weryfikacji i eksperymentów awarii (LAB1–LAB6)](#7-wyniki-weryfikacji-i-eksperymentów-awarii-lab1lab6)
8. [Wykorzystana dokumentacja techniczna (EK_03) oraz deklaracja AI](#8-wykorzystana-dokumentacja-techniczna-ek_03-oraz-deklaracja-ai)

---

## 1. Autorzy i podział odpowiedzialności

Projekt wykonano w parze. Każdy autor odpowiada za dwie mikrousługi domenowe.

| Autor | Nr albumu | Mikrousługa | Odpowiedzialność | Własne dane | Endpointy (bez prefiksu bramki) |
|---|---|---|---|---|---|
| Dawid Bajek | 131402 | **Parking Service** (`services/parking-service`, `:8101`) | Rejestr parkingów i miejsc, typy i statusy miejsc, reguła przejść statusów, cache odczytu miejsca, konsument zdarzeń rezerwacji | SQLite `app.db`: `parking_lots`, `parking_spaces`, `processed_events` | `GET/POST /parking-lots`, `GET /parking-lots/{id}`, `GET/POST /parking-lots/{id}/spaces`, `GET /spaces/{id}`, `PATCH /spaces/{id}/status`, `POST /spaces/consume-events` |
| Dawid Bajek | 131402 | **Reservation Service** (`services/reservation-service`, `:8102`) | Rezerwacje miejsc: sprawdzenie miejsca w Parking Service, publikacja zdarzenia `ReservationCreated`, cache odczytu rezerwacji | SQLite `reservations.db`: `reservations` | `POST /reservations`, `GET /reservations`, `GET /reservations/{id}` |
| Krzysztof Dąbrowski | 131421 | **Parking Session Service** (`services/parking-session-service`, `:8103`) | Sesje postoju: wjazd, wyjazd, czas postoju, jedna aktywna sesja na miejsce, cache odczytu sesji, konsument zdarzeń płatności | SQLite `sessions.db`: `parking_sessions`, `processed_events` | `POST/GET /sessions`, `GET /sessions/{id}`, `POST /sessions/{id}/end`, `POST /sessions/consume-events` |
| Krzysztof Dąbrowski | 131421 | **Billing Service** (`services/billing-service`, `:8104`) | Wycena postoju na podstawie czasów z usługi sesji, płatności, publikacja zdarzenia `PaymentCompleted` | SQLite `billing.db`: `payments` | `GET /billing/quote/{session_id}`, `POST /billing/payments/{session_id}` |

**Wkład w infrastrukturę i testy:**

- **Dawid Bajek** — trasy `parking` i `reservations` w bramce, testy integracyjne przez bramkę dla Parking Service i Reservation Service (`tests/integration/test_parking_reservation_gateway.py`, 7 testów), `Dockerfile`, `.dockerignore` i wpisy w `compose.yaml` dla swoich usług, eksperymenty awarii swoich przepływów.
- **Krzysztof Dąbrowski** — projekt bramki z trasami `session` i `billing`, serwer Eureka w repozytorium (`eureka-server/`), wspólny `compose.yaml` z infrastrukturą (Eureka, Redis, RabbitMQ, bramka), obrazy wieloetapowe bramki i Eureki, moduł `messaging.py` (`RabbitEventBroker`, `InMemoryEventBroker`) dostosowany z pakietu `lab5-support`, testy integracyjne sesji i płatności (`tests/integration/test_session_billing_gateway.py`, 4 testy).

---

## 2. Opis domeny biznesowej i granice kontekstów (DDD)

**Problem.** Parking musi wiedzieć, jakie ma miejsca i w jakim są stanie, pozwalać je rezerwować, rejestrować rzeczywisty postój pojazdów i rozliczać go. Bez jednego systemu łatwo o podwójne przydzielenie miejsca, utratę informacji o postoju i rozbieżność między zajętością a płatnościami. Parkivo dzieli te odpowiedzialności na cztery usługi, z których każda jest jedynym właścicielem swoich danych.

**Słownik (Ubiquitous Language):**

| Pojęcie | Znaczenie | Kontekst (właściciel) |
|---|---|---|
| Parking | Obiekt z nazwą i adresem, grupuje miejsca | Infrastruktura parkingu (Parking Service) |
| Miejsce | Ponumerowane miejsce (np. `A-01`) na parkingu, unikalne w obrębie parkingu | Parking Service |
| Typ miejsca | `STANDARD`, `DISABLED`, `EV` — cecha miejsca | Parking Service |
| Status miejsca | `FREE`, `RESERVED`, `OCCUPIED`, `OUT_OF_SERVICE` — bieżący stan, zmieniany tylko dozwolonymi przejściami | Parking Service |
| Rezerwacja | Prawo użytkownika do miejsca; nie jest statusem miejsca | Rezerwacje (Reservation Service) |
| Sesja postoju | Jeden postój pojazdu: wjazd (`started_at`) i wyjazd (`ended_at`); aktywna, gdy `ended_at = null` | Postój (Parking Session Service) |
| Wycena | Kwota za postój: 5 PLN za każdą rozpoczętą godzinę zakończonej sesji | Rozliczenia (Billing Service) |
| Płatność | Zapis opłacenia sesji; jedna płatność na sesję | Billing Service |
| Zdarzenie domenowe | Fakt ogłaszany innym usługom: `ReservationCreated`, `PaymentCompleted` | producent zdarzenia |

| Usługa | Kontekst | Właściciel danych | Baza | Najważniejsze reguły |
|---|---|---|---|---|
| Parking Service | Infrastruktura parkingu | parkingi, miejsca, przetworzone zdarzenia rezerwacji | SQLite na wolumenie `parking_data` | unikalna nazwa parkingu i numer miejsca w parkingu (`409`); tylko dozwolone przejścia statusów, np. `OCCUPIED → RESERVED` daje `409` |
| Reservation Service | Rezerwacje | rezerwacje | SQLite na wolumenie `reservation_data` | rezerwacja tylko wolnego (`FREE`) miejsca (`409`), brak miejsca `404`, niedostępny Parking Service `503` |
| Parking Session Service | Postój | sesje, przetworzone zdarzenia płatności | SQLite na wolumenie `session_data` | jedna aktywna sesja na miejsce (`409`), sesji nie da się zakończyć dwa razy (`409`) |
| Billing Service | Rozliczenia | płatności | SQLite na wolumenie `billing_data` | wycena tylko zakończonej sesji (`409`), jedna płatność na sesję (`409`) |

**Diagram 4 — granice kontekstów i własność danych:**

```mermaid
flowchart LR
    subgraph KP[Kontekst: infrastruktura parkingu · Dawid Bajek]
        P[Parking Service] --- PD[(app.db · parkingi, miejsca, processed_events)]
    end
    subgraph KR[Kontekst: rezerwacje · Dawid Bajek]
        R[Reservation Service] --- RD[(reservations.db · rezerwacje)]
    end
    subgraph KS[Kontekst: postój · Krzysztof Dąbrowski]
        S[Parking Session Service] --- SD[(sessions.db · sesje, processed_events)]
    end
    subgraph KB[Kontekst: rozliczenia · Krzysztof Dąbrowski]
        B[Billing Service] --- BD[(billing.db · płatności)]
    end
    R -->|HTTP GET /spaces/id| P
    R -.->|zdarzenie ReservationCreated| P
    B -->|HTTP GET /sessions/id| S
    B -.->|zdarzenie PaymentCompleted| S
```

Żadna usługa nie czyta bazy innej usługi (Database per Service). Dane z innego kontekstu są pobierane przez jego API (linie ciągłe) albo przychodzą jako zdarzenia (linie przerywane).

**Jak unikamy monolitu rozproszonego i nadmiernego DRY.** Usługi można wdrażać i restartować niezależnie (scenariusz restartu w [sekcji 7](#7-wyniki-weryfikacji-i-eksperymentów-awarii-lab1lab6)), mają osobne bazy, a zmiana statusu miejsca po rezerwacji odbywa się asynchronicznie, więc Reservation Service nie czeka na zapis w Parking Service. Wywołania synchroniczne są tylko tam, gdzie decyzja wymaga aktualnych danych (czy miejsce jest wolne, czy sesja się zakończyła). Nie współdzielimy modeli domenowych ani ORM — każda usługa ma własne `models.py` i `db_models.py`. Powielone są jedynie techniczne adaptery (`messaging.py`, `cache.py`, `database.py`, atrapa Redisa w testach), skopiowane do każdej usługi, żeby zmiana w jednej nie wymuszała wspólnego wydania. Dlatego w `.sonarcloud.properties` wyłączono je z wykrywania duplikacji w SonarCloud (`sonar.cpd.exclusions`); pozostałe reguły analizy nadal je obejmują.

**Strangler Fig i wersjonowanie przez bramkę.** Klient zna tylko adresy `/api/...` na porcie 8080. Nową wersję usługi można wprowadzić, dodając trasę, np. `/api/v2/spaces/**` → `lb://PARKING-SERVICE-V2`, i stopniowo przenosić na nią ruch, pozostawiając starą trasę dla dotychczasowych klientów. W ten sam sposób fragmenty starego systemu można zastępować usługami, zmieniając tylko konfigurację tras.

---

## 3. Architektura systemu i konfiguracja kontenerowa (LAB1–LAB6)

**Diagram 1 — architektura kontenerowa i sieciowa:**

```mermaid
flowchart LR
    K[Klient na hoście] -->|127.0.0.1:8080| G
    subgraph N[Sieć Docker Compose · parkivo_default]
        G[api-gateway · 8080]
        G --> P[parking-service · 8101]
        G --> R[reservation-service · 8102]
        G --> S[parking-session-service · 8103]
        G --> B[billing-service · 8104]
        R -->|HTTP| P
        B -->|HTTP| S
        R -->|reservation.created| X[rabbitmq · exchange parkivo.events]
        B -->|payment.completed| X
        X -->|parking.reservation-events| P
        X -->|parking-session.payment-events| S
        P --> C[(redis · 6379)]
        R --> C
        S --> C
        G -. pobranie rejestru .-> E[eureka · 8761]
        P -. rejestracja .-> E
        R -. rejestracja .-> E
        S -. rejestracja .-> E
        B -. rejestracja .-> E
    end
    P --> V1[(parking_data · /data/app.db)]
    R --> V5[(reservation_data · /data/reservations.db)]
    S --> V2[(session_data · /data/sessions.db)]
    B --> V3[(billing_data · /data/billing.db)]
    X --> V4[(rabbitmq_data)]
```

| Kontener | Obraz / kontekst | `expose` | `ports` (host) | Najważniejsze zmienne | Wolumen |
|---|---|---|---|---|---|
| `eureka` | `./eureka-server` (Maven → JRE) | `8761` | `127.0.0.1:8761` (panel) | — | — |
| `redis` | `redis:7-alpine`, bez zapisu na dysk | `6379` | — | — | — |
| `rabbitmq` | `rabbitmq:3.13-management-alpine` | `5672` | `127.0.0.1:15672` (panel) | `RABBITMQ_DEFAULT_USER/PASS=guest` | `rabbitmq_data` |
| `parking-service` | `./services/parking-service` | `8101` | — | `DATABASE_URL=sqlite:////data/app.db`, `REDIS_URL=redis://redis:6379/0`, `CACHE_PREFIX`, `RABBITMQ_URL`, `EUREKA_SERVER_URL=http://eureka:8761`, `INSTANCE_HOST/IP=parking-service` | `parking_data:/data` |
| `reservation-service` | `./services/reservation-service` | `8102` | — | `DATABASE_URL=sqlite:////data/reservations.db`, `REDIS_URL`, `CACHE_PREFIX`, `RABBITMQ_URL`, `EUREKA_SERVER_URL`, `INSTANCE_HOST/IP=reservation-service` | `reservation_data:/data` |
| `parking-session-service` | `./services/parking-session-service` | `8103` | — | `DATABASE_URL=sqlite:////data/sessions.db`, `REDIS_URL`, `CACHE_PREFIX`, `RABBITMQ_URL`, `EUREKA_SERVER_URL`, `INSTANCE_HOST/IP=parking-session-service` | `session_data:/data` |
| `billing-service` | `./services/billing-service` | `8104` | — | `DATABASE_URL=sqlite:////data/billing.db`, `RABBITMQ_URL`, `EUREKA_SERVER_URL`, `INSTANCE_HOST/IP=billing-service` | `billing_data:/data` |
| `api-gateway` | `./gateway` (Maven → JRE) | `8080` | `127.0.0.1:8080` | `SERVER_ADDRESS=0.0.0.0`, `GATEWAY_EUREKA_URL=http://eureka:8761/eureka/` | — |

`RABBITMQ_URL=amqp://guest:guest@rabbitmq:5672/%2F` dla wszystkich usług. Każdy kontener ma `healthcheck` (HTTP `/health`, `redis-cli ping`, `rabbitmq-diagnostics`), a zależności są uruchamiane przez `depends_on` z `condition: service_healthy`: usługi czekają na Eurekę, Redis i RabbitMQ, Reservation Service na Parking Service, Billing na usługę sesji, a bramka na wszystkie cztery usługi.

**Izolacja i luźne sprzężenie.** Jedynym punktem wejścia dla klienta jest bramka `127.0.0.1:8080`; porty usług, Redisa i AMQP są dostępne tylko w sieci Compose (`expose`), a na hoście opublikowano jeszcze jedynie panele diagnostyczne Eureki i RabbitMQ (oba tylko na `127.0.0.1`). Usługi komunikują się po nazwach DNS z Compose i odnajdują się przez Eurekę po nazwach logicznych, więc żaden adres ani port innej usługi nie jest wpisany w kod. Obrazy Python (`python:3.12-slim`) instalują zależności przed skopiowaniem kodu (cache warstw) z pliku `requirements.lock` — zablokowane wersje z sumami kontrolnymi (`--require-hashes`) i wyłącznie gotowe paczki (`--only-binary :all:`), więc podczas budowania nie są wykonywane skrypty instalacyjne pakietów — i działają jako użytkownik bez uprawnień administratora; bramka i Eureka są budowane wieloetapowo (Maven → JRE), więc w obrazie nie ma Mavena ani kodu źródłowego.

---

## 4. Kontrakty komunikacji synchronicznej (API Gateway + REST + Eureka)

**Trasy bramki** (`gateway/src/main/resources/application.yml`; `discovery.locator.enabled: false`, timeouty 1000 ms na połączenie i 5 s na odpowiedź, każda odpowiedź z trasy ma `X-Gateway: lab4`):

| Ścieżka klienta (`127.0.0.1:8080`) | ID trasy | URI | Ścieżka po `StripPrefix=1` |
|---|---|---|---|
| `/api/parking-lots`, `/api/parking-lots/**`, `/api/spaces/**` | `parking` | `lb://PARKING-SERVICE` | `/parking-lots/...`, `/spaces/...` |
| `/api/reservations`, `/api/reservations/**` | `reservations` | `lb://RESERVATION-SERVICE` | `/reservations/...` |
| `/api/sessions`, `/api/sessions/**` | `session` | `lb://PARKING-SESSION-SERVICE` | `/sessions/...` |
| `/api/billing/quote/{id}`, `/api/billing/payments/{id}` | `billing` | `lb://BILLING-SERVICE` | `/billing/...` |

Endpointy `/health`, `/ready`, `/docs` i `/openapi.json` pozostają wewnątrz usług (brak trasy → `404` z bramki bez `X-Gateway`).

**Endpointy** (ścieżki zewnętrzne):

| Metoda i ścieżka | Sukces | Błędy | Znaczenie |
|---|---|---|---|
| `GET /api/parking-lots` | 200 | — | lista parkingów z liczbą miejsc (`spaces_total`) |
| `POST /api/parking-lots` | 201 | 409, 422 | utworzenie parkingu: `name`, `address` oraz opcjonalnie `city`, `opening_hours`, `description` |
| `GET /api/parking-lots/{id}` | 200 | 404, 422 | jeden parking |
| `GET /api/parking-lots/{id}/spaces?status=&type=` | 200 (`[]` gdy brak) | 404, 422 | miejsca parkingu z filtrami |
| `POST /api/parking-lots/{id}/spaces` | 201 | 404, 409, 422 | dodanie miejsca (status `FREE`) |
| `GET /api/spaces/{id}` | 200 + `X-Cache` | 404, 422 | miejsce z cache Redis lub SQLite |
| `PATCH /api/spaces/{id}/status` | 200 | 404, 409, 422 | zmiana statusu regułą przejść, unieważnienie cache |
| `POST /api/spaces/consume-events` | 200 | 503 | odbiór zdarzeń rezerwacji |
| `POST /api/reservations` | 201 | 404, 409, 422, 502, 503 | rezerwacja wolnego miejsca + publikacja zdarzenia |
| `GET /api/reservations`, `GET /api/reservations/{id}` | 200 (+ `X-Cache` dla `/{id}`) | 404 | rezerwacje |
| `POST /api/sessions` | 201 | 409, 422 | rozpoczęcie postoju |
| `GET /api/sessions`, `GET /api/sessions/{id}` | 200 (+ `X-Cache`) | 404, 422 | sesje |
| `POST /api/sessions/{id}/end` | 200 | 404, 409, 422 | zakończenie postoju, unieważnienie cache |
| `POST /api/sessions/consume-events` | 200 | 422, 503 | odbiór zdarzeń płatności |
| `GET /api/billing/quote/{id}` | 200 | 404, 409, 502, 503 | wycena zakończonej sesji |
| `POST /api/billing/payments/{id}` | 201 | 404, 409, 422, 503 | płatność + publikacja zdarzenia |

Przykład — rezerwacja przez bramkę:

```json
POST /api/reservations
{"space_id": 1, "user_id": "jan"}

201 Created, X-Gateway: lab4
{"space_id": 1, "user_id": "jan", "id": 1, "status": "ACTIVE"}

409 Conflict (miejsce nie jest FREE)
{"detail": "Space not available"}
```

**Kody błędów.** `404` — brak zasobu (z kodu usługi, z `X-Gateway`) albo brak trasy (z bramki, bez `X-Gateway`); `409` — konflikt z aktualnym stanem (reguła biznesowa, duplikat); `422` — niepoprawne dane (walidacja Pydantic, format `{"detail": [...]}`); `502` — usługa zależna zwróciła nieoczekiwany błąd; `503` — usługa zależna lub broker niedostępny. Błędy z `HTTPException` mają format `{"detail": "opis"}`.

**Wywołania między usługami.** Reservation Service → Parking Service (`GET /spaces/{id}`, limit 2 s) i Billing Service → Parking Session Service (`GET /sessions/{id}`, limit 3 s) odbywają się przez `do_service()` z `py-eureka-client`, po nazwie logicznej, bez bramki. Odpowiedź `404` zależności jest mapowana na `404`, inne błędy HTTP na `502`, brak połączenia lub przekroczenie limitu na `503`. Limity są krótsze niż `response-timeout` bramki (5 s), więc klient dostaje kontrolowany komunikat usługi, a nie przerwane połączenie.

**Cache Redis (cache-aside).** Parking Service buforuje `GET /spaces/{id}`, Reservation Service `GET /reservations/{id}`, a Parking Session Service `GET /sessions/{id}`: klucz `<CACHE_PREFIX>:<zasób>:<id>`, TTL 60 s, wartość to JSON odpowiedzi. Nagłówek `X-Cache` przyjmuje `MISS` (odczyt z bazy i zapis do cache), `HIT` (z cache) albo `BYPASS` (Redis niedostępny — odpowiedź z bazy). Każdy zapis zmieniający zasób usuwa klucz **po** commicie w bazie. Awaria Redisa nie blokuje odczytów ani zapisów. W kontenerach zatrzymany Redis oznacza nierozwiązywalną nazwę `redis`, a domyślna odpowiedź DNS Dockera trwała ok. 8 s — dłużej niż limit bramki (5 s), co dawało `504`. Dlatego Parking Service, Reservation Service i Parking Session Service mają w `compose.yaml` `dns_opt` (`timeout:1`, `attempts:1`), dzięki czemu odpowiadają `200` z `X-Cache: BYPASS` w ok. 1 s.

**Diagram 2 — sekwencja synchroniczna (odczyt miejsca i rezerwacja):**

```mermaid
sequenceDiagram
    participant K as Klient
    participant G as API Gateway
    participant E as Eureka
    participant R as Reservation Service
    participant P as Parking Service
    participant C as Redis
    participant D as SQLite
    G->>E: pobranie rejestru co kilkadziesiąt sekund
    K->>G: GET /api/spaces/1
    G->>P: GET /spaces/1 (lb://PARKING-SERVICE)
    P->>C: GET klucz miejsca
    alt wpis w cache
        C-->>P: JSON miejsca
        P-->>G: 200, X-Cache: HIT
    else brak wpisu
        C-->>P: brak
        P->>D: SELECT miejsca
        P->>C: SET klucz, TTL 60 s
        P-->>G: 200, X-Cache: MISS
    end
    G-->>K: odpowiedź + X-Gateway: lab4
    K->>G: POST /api/reservations
    G->>R: POST /reservations
    R->>P: GET /spaces/1 (adres z Eureki, limit 2 s)
    P-->>R: status FREE
    R-->>G: 201 rezerwacja
    G-->>K: 201 + X-Gateway: lab4
```

Pełne przykłady żądań i odpowiedzi dla wszystkich endpointów: [docs/historia-labow.md](docs/historia-labow.md) (sekcje 4, 12–15).

---

## 5. Kontrakty komunikacji asynchronicznej (RabbitMQ + Saga)

Oba przepływy korzystają z trwałego exchange `parkivo.events` (typ `topic`), trwałych kolejek, wiadomości JSON z `delivery_mode=2` i ręcznego potwierdzania (`auto_ack=False`).

| Element | Przepływ rezerwacji (Dawid Bajek) | Przepływ płatności (Krzysztof Dąbrowski) |
|---|---|---|
| Producent | Reservation Service, po utworzeniu rezerwacji | Billing Service, po zapisaniu płatności |
| Zdarzenie | `ReservationCreated` | `PaymentCompleted` |
| Routing key | `reservation.created` | `payment.completed` |
| Kolejka | `parking.reservation-events` | `parking-session.payment-events` |
| Konsument | Parking Service, `POST /spaces/consume-events` | Parking Session Service, `POST /sessions/consume-events` |
| Skutek | miejsce `FREE → RESERVED`, usunięcie cache miejsca | sesja `is_paid=true`, usunięcie cache sesji |
| Broker niedostępny u producenta | `503`, rezerwacja cofnięta | `503`, płatność zapisana bez `published_at`, ponowienie publikuje to samo `event_id` |

```json
{"event_id": "evt-cb4660cf83a140d1a17c59f904dbd5e1", "event_type": "ReservationCreated", "reservation_id": 1, "space_id": 1, "user_id": "jan", "occurred_at": "2026-12-07T19:05:54.083310+00:00"}
```

```json
{"event_id": "evt-7c52c7980c524515b02c789eff0eda48", "event_type": "PaymentCompleted", "payment_id": 12, "session_id": 7, "amount": 10, "currency": "PLN", "occurred_at": "2026-11-17T12:30:00+00:00"}
```

**ACK/NACK i idempotentność.** Konsument pobiera wiadomość (`basic_get`), w jednej transakcji SQLite sprawdza, czy `event_id` jest już w tabeli `processed_events`, wprowadza zmianę i zapisuje `event_id`. Po commicie usuwa wpis cache, a dopiero potem potwierdza wiadomość (`basic_ack`). Duplikat jest potwierdzany bez drugiej zmiany stanu. Błąd infrastruktury (np. Redis) daje `basic_nack` z `requeue=True`, a ponowienie kończy pracę. Zdarzenie, którego nie da się zastosować (w Parking Service: miejsce nie jest wolne albo nie istnieje), jest zapisywane jako `rejected` i potwierdzane, żeby nie krążyło w kolejce bez końca.

**Saga — choreografia.** Nie ma koordynatora procesu: producent ogłasza fakt, a konsument sam decyduje o reakcji. Konsekwencją jest spójność ostateczna — do odbioru zdarzenia miejsce pozostaje `FREE`, a sesja nieopłacona. Kompensacja odrzuconej rezerwacji nie jest zaimplementowana (opis ograniczeń w [sekcji 7](#7-wyniki-weryfikacji-i-eksperymentów-awarii-lab1lab6)).

**Diagram 3 — sekwencja asynchroniczna (rezerwacja):**

```mermaid
sequenceDiagram
    participant K as Klient
    participant R as Reservation Service
    participant X as RabbitMQ
    participant P as Parking Service
    participant D as SQLite
    participant C as Redis
    K->>R: POST /api/reservations
    R->>X: basic_publish reservation.created, delivery_mode 2
    R-->>K: 201 rezerwacja
    Note over X: wiadomość czeka w trwałej kolejce parking.reservation-events
    K->>P: POST /api/spaces/consume-events
    P->>X: basic_get, auto_ack False
    X-->>P: ReservationCreated
    P->>D: BEGIN, sprawdzenie event_id, status RESERVED, zapis event_id, COMMIT
    P->>C: DEL klucz miejsca
    P->>X: basic_ack
    P-->>K: 200 consumed_messages 1, applied 1
```

Przepływ płatności przebiega tak samo: Billing Service publikuje `payment.completed`, a Parking Session Service ustawia `is_paid` i usuwa cache sesji.

---

## 6. Instrukcja uruchomienia, testowania i zatrzymania systemu

**Wymagania:** Docker Desktop (próby: Docker Engine 24.0.6, Compose 2.23.0) oraz Python 3.12 do testów uruchamianych z hosta. Porty `8080`, `8761` i `15672` na hoście muszą być wolne.

**Uruchomienie** (z głównego katalogu projektu; pierwsze budowanie trwa kilka minut, bo Maven pobiera zależności bramki i Eureki):

```powershell
docker compose up --build -d
docker compose ps
```

Po chwili wszystkie kontenery mają status `Up (healthy)`. Panele: Eureka `http://127.0.0.1:8761`, RabbitMQ `http://127.0.0.1:15672` (`guest`/`guest`).

**Panel Parkivo** działa pod [http://127.0.0.1:8080/](http://127.0.0.1:8080/) lub na porcie ustawionym w `GATEWAY_HOST_PORT`. Bramkę i [pliki HTML, CSS, JS oraz SVG](gateway/src/main/resources/static/) uruchamia ten sam kontener. Po edycji frontendu wystarczy przebudować bramkę poleceniem `docker compose up -d --build --no-deps api-gateway`.

- Kliknij nazwę parkingu, aby wybrać lub dodać obiekt. Kafelki ze statystykami filtrują listę miejsc. Przycisk z trzema kropkami otwiera szczegóły miejsca.
- Na karcie miejsca możesz utworzyć rezerwację lub zarejestrować wjazd. Po zakończeniu postoju otwórz **Płatności** i wybierz **Rozlicz**. Potwierdzenie zapisuje opłatę w aplikacji bez pobierania pieniędzy.
- Po rezerwacji i płatności panel wywołuje odpowiedni endpoint `consume-events`, który przetwarza także wcześniejsze zdarzenia oczekujące w danej kolejce. Wjazd i wyjazd wymagają osobnego zapisu sesji i zmiany statusu miejsca. Przy rozbieżności aktywny postój ma pierwszeństwo w widoku zajętości. Ręczna zmiana statusu miejsca nie anuluje wpisu w usłudze rezerwacji.
- Parking ma opcjonalne pola `city`, `opening_hours` i `description` (panel pokazuje je pod nazwą parkingu i na liście wyboru). Pole `spaces_total` jest liczone z tabeli miejsc. Starsza baza w wolumenie dostaje nowe kolumny przy starcie Parking Service (`app/schema.py`), więc `docker compose down -v` nie jest potrzebne.

**Przykładowe zapytania przez bramkę:**

```powershell
curl.exe -i http://127.0.0.1:8080/api/parking-lots
curl.exe -i http://127.0.0.1:8080/api/spaces/1
curl.exe -i -X POST http://127.0.0.1:8080/api/reservations -H "Content-Type: application/json" --data-binary "@rezerwacja.json"
curl.exe -i -X POST http://127.0.0.1:8080/api/spaces/consume-events
curl.exe -i http://127.0.0.1:8080/api/sessions
```

Plik `rezerwacja.json` zawiera `{"space_id": 1, "user_id": "jan"}` (w PowerShell 5.1 ciało JSON podane bezpośrednio w `-d` traci cudzysłowy, dlatego używamy pliku).

**Testy.** Środowisko z Pythonem 3.12 (`datetime.fromisoformat` w testach Billing wymaga co najmniej 3.11):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r tests/requirements.txt -r services/parking-service/requirements.txt -r services/reservation-service/requirements.txt -r services/parking-session-service/requirements.txt -r services/billing-service/requirements.txt
```

Plik `requirements.txt` każdej usługi zawiera zakresy wersji i służy do środowiska na hoście; obrazy instalują `requirements.lock` wygenerowany z niego poleceniem `pip-compile --generate-hashes --strip-extras --allow-unsafe --output-file requirements.lock requirements.txt` (pakiet `pip-tools`, Python 3.12). Po zmianie `requirements.txt` plik blokady trzeba wygenerować ponownie.

Testy jednostkowe (atrapy `MemoryRedis`, `FakeEurekaClient`, `InMemoryEventBroker`; bez Dockera). Każdą usługę uruchamia się z jej katalogu, bo wszystkie mają pakiet `app`:

```powershell
cd services\parking-service; ..\..\.venv\Scripts\python.exe -m pytest -q; cd ..\..
cd services\reservation-service; ..\..\.venv\Scripts\python.exe -m pytest -q; cd ..\..
cd services\parking-session-service; ..\..\.venv\Scripts\python.exe -m pytest -q; cd ..\..
cd services\billing-service; ..\..\.venv\Scripts\python.exe -m pytest -q; cd ..\..
```

Testy integracyjne przez bramkę (przy uruchomionym `docker compose up -d`; inny adres bramki przez zmienną `GATEWAY_URL`):

```powershell
.venv\Scripts\python.exe -m pytest tests/integration -q
```

Testy uruchamia się dopiero, gdy trasy odpowiadają `200` (np. `curl.exe -i http://127.0.0.1:8080/api/reservations` i `/api/sessions`). Usługi i bramka korzystają z lokalnej kopii rejestru Eureki odświeżanej co kilkadziesiąt sekund, więc tuż po starcie wywołanie innej usługi może się jeszcze nie udać. W jednym z sześciu czystych uruchomień (07.12.2026) 3 testy nie przeszły zaraz po starcie, a pięć kolejnych dało 11/11; jeżeli test zawiedzie tuż po starcie, należy go powtórzyć po kilkudziesięciu sekundach.

**macOS i Linux.** Polecenia `docker compose` są takie same. Obrazy działają także na procesorach Apple (`arm64`): obrazy bazowe mają wersje `arm64`, a paczki z `requirements.lock` są dostępne dla obu architektur (budowanie obrazów Parking Service i Reservation Service dla `linux/arm64` sprawdzono 07.12.2026 w emulacji). Środowisko testowe i testy w powłoce `bash`/`zsh`:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r tests/requirements.txt -r services/parking-service/requirements.txt -r services/reservation-service/requirements.txt -r services/parking-session-service/requirements.txt -r services/billing-service/requirements.txt
for s in parking-service reservation-service parking-session-service billing-service; do (cd services/$s && ../../.venv/bin/python -m pytest -q); done
.venv/bin/python -m pytest tests/integration -q
curl -i -X POST http://127.0.0.1:8080/api/reservations -H "Content-Type: application/json" -d '{"space_id": 1, "user_id": "jan"}'
```

**Zatrzymanie:**

```powershell
docker compose logs --tail=30 parking-service   # podgląd logów jednej usługi
docker compose down                             # zatrzymanie, dane na wolumenach zostają
docker compose down -v                          # zatrzymanie i usunięcie wolumenów (utrata danych)
```

---

## 7. Wyniki weryfikacji i eksperymentów awarii (LAB1–LAB6)

**Stan systemu po `docker compose up --build -d`** (07.12.2026):

```text
SERVICE                   STATUS                    PORTS
api-gateway               Up 12 minutes (healthy)   127.0.0.1:8080->8080/tcp
billing-service           Up 12 minutes (healthy)   8104/tcp
eureka                    Up 13 minutes (healthy)   127.0.0.1:8761->8761/tcp
parking-service           Up 12 minutes (healthy)   8101/tcp
parking-session-service   Up 12 minutes (healthy)   8103/tcp
rabbitmq                  Up 13 minutes (healthy)   4369/tcp, 5671-5672/tcp, 15671/tcp, 15691-15692/tcp, 25672/tcp, 127.0.0.1:15672->15672/tcp
redis                     Up 13 minutes (healthy)   6379/tcp
reservation-service       Up 12 minutes (healthy)   8102/tcp
```

Rejestr Eureki (`/eureka/apps`) i kolejki RabbitMQ (`rabbitmqctl list_queues`, `list_bindings`):

```text
BILLING-SERVICE          billing-service:8104          UP
PARKING-SERVICE          parking-service:8101          UP
PARKING-SESSION-SERVICE  parking-session-service:8103  UP
RESERVATION-SERVICE      reservation-service:8102      UP

name                            durable  messages_ready  messages_unacknowledged
parking.reservation-events      true     0               0
parking-session.payment-events  true     0               0

parkivo.events → parking-session.payment-events  (payment.completed)
parkivo.events → parking.reservation-events      (reservation.created)
```

**Wyniki testów** (Python 3.12):

| Zestaw | Wynik |
|---|---:|
| Parking Service — jednostkowe | 36/36 |
| Reservation Service — jednostkowe | 22/22 |
| Parking Session Service — jednostkowe | 17/17 |
| Billing Service — jednostkowe | 10/10 |
| Integracyjne przez bramkę w kontenerach (`tests/integration`) | 11/11 |
| **Razem** | **96/96** |

**Eksperymenty:**

| Eksperyment | Wynik | Szczegóły |
|---|---|---|
| Trwałość po `down`/`up` | Parking `LAB6-…` i miejsce `RESERVED` przetrwały `docker compose down` i `up -d`; sesja zachowała `is_paid=true`, płatność `event_id` i `published_at`. Rezerwacja (`id=1`) przetrwała `down`/`up` oraz `docker compose restart reservation-service` (wolumen `parkivo_reservation_data`). Pierwszy odczyt po starcie `X-Cache: MISS`. | historia: sekcje 10 i 17; rezerwacje: próba z 07.12.2026 |
| Cache `MISS` → `HIT`, awaria Redisa | Dwa odczyty dają `MISS`, potem `HIT`; `PATCH` unieważnia wpis (`MISS` z nowym statusem). Przy niedostępnym Redisie odczyt `200` z `X-Cache: BYPASS`, zapis zatwierdzony w bazie. W kontenerach (07.12.2026, `docker compose stop redis`): `GET /api/reservations/{id}`, `GET /api/spaces/1` i `GET /api/sessions/{id}` przez bramkę — `200`, `BYPASS`, ok. 1 s; rezerwacja: klucz `…:reservation:{id}` z TTL 60 s, `MISS` → `HIT`, po starcie Redisa znowu `MISS`. | historia: sekcje 6, 13 |
| Usługa zależna zatrzymana → `503` | Zatrzymany Parking Service: `POST /api/reservations` daje `503` `Parking Service is unavailable`, a lista rezerwacji działa. Zatrzymana usługa sesji: wycena `503`. | historia: sekcje 8, 9, 15 |
| `404` trasy a `404` zasobu | `GET /not-a-route` — `404` w formacie WebFlux bez `X-Gateway`; `GET /api/spaces/999999999` — `404` `{"detail": "Space 999999999 not found"}` z `X-Gateway: lab4`. | historia: sekcja 8 |
| Zatrzymana usługa przy działającej bramce | Po wymuszonym zatrzymaniu bramka zwracała `500` bez `X-Gateway` (nieaktualny wpis w kopii rejestru); po ponownym starcie usługi trasa działała po 3 s bez restartu bramki. Zatrzymana bramka — odmowa połączenia, porty usług działają. | historia: sekcja 8 |
| Buforowanie przy wyłączonym konsumencie | Rezerwacja przy działającym Parking Service, potem jego zatrzymanie: kolejka `Ready=1` przez cały przestój; po wznowieniu odbiór `applied: 1`, kolejka `Ready=0`. Analogicznie dla płatności (`Ready: 1` przez 5 s przestoju). | historia: sekcje 9, 16 |
| Duplikat `event_id` | Dwie identyczne wiadomości: `consumed_messages: 2`, `unique_events_processed: 1` (rezerwacje i płatności), stan zmieniony raz. | historia: sekcje 9, 16 |
| Odrzucone żądania nie publikują | `422`, `404`, `409` przy rezerwacji i płatności — kolejki bez nowych wiadomości. | historia: sekcje 9, 16 |
| Broker zatrzymany | Rezerwacja i odbiór `503`, odczyty `200`; po starcie RabbitMQ przepływ działa bez restartu usług. | historia: sekcje 9, 16 |
| Izolacja `expose` | Przez `127.0.0.1:8080` — `200` z `X-Gateway`; bezpośrednio `127.0.0.1:8101`, `8102`, `8103`, `8104`, `6379`, `5672` — odmowa połączenia. | historia: sekcje 10, 17 |
| Restart pojedynczego kontenera | `docker compose restart parking-service`: przez ok. 2 s `500` z bramki, potem `200`; pozostałe kontenery bez restartu, usługa ponownie `UP` w Eurece. Dla usługi sesji powrót po 6,4 s. | historia: sekcje 10, 17 |

**Zrzuty ekranu** (weryfikacja przez bramkę — trasy, cache, zapis, konflikt rezerwacji):

| Trasy i `404` z bramki | Cache `MISS` → `HIT` |
|---|---|
| ![Trasy przez bramkę](docs/screenshots/img_5.png) | ![Cache przez bramkę](docs/screenshots/img_6.png) |
| **Zapis i unieważnienie cache** | **Konflikt rezerwacji `409`** |
| ![Zapis przez bramkę](docs/screenshots/img_7.png) | ![Konflikt rezerwacji](docs/screenshots/img_8.png) |

**Ograniczenia.** Spójność ostateczna między rezerwacją a statusem miejsca: w oknie przed odbiorem zdarzenia można zarezerwować to samo miejsce drugi raz (sprawdzone 07.12.2026 — druga rezerwacja `201`, a jej zdarzenie konsument odrzucił jako `rejected`), przy czym rezerwacja pozostaje aktywna, bo nie ma kompensacji. Brak wzorca Transactional Outbox w Reservation Service — zapis rezerwacji i publikacja są osobnymi krokami, a przy niedostępnym brokerze zapis jest cofany. Odbiór zdarzeń wyzwalany endpointem, a nie stałym konsumentem. Jedna instancja każdej usługi (krótka przerwa przy restarcie). Domyślne konto RabbitMQ `guest:guest` w `compose.yaml`. Bramka nie uwierzytelnia żądań.

---

## 8. Wykorzystana dokumentacja techniczna (EK_03) oraz deklaracja AI

| Źródło | Zastosowanie w projekcie | Weryfikacja |
|---|---|---|
| [FastAPI — Request Body](https://fastapi.tiangolo.com/tutorial/body/), [Handling Errors](https://fastapi.tiangolo.com/tutorial/handling-errors/), [Testing](https://fastapi.tiangolo.com/tutorial/testing/), [Lifespan](https://fastapi.tiangolo.com/advanced/events/) | modele wejścia i wyjścia, `422`, `HTTPException` (`404`, `409`), `TestClient` z `create_app()`, start i zamknięcie zasobów | testy jednostkowe wszystkich usług |
| [SQLAlchemy — transakcje sesji](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html) | jedna transakcja na operację (`sessions.begin()`), zmiana stanu i zapis `event_id` razem | testy trwałości i idempotentności |
| [Redis SET — opcja EX](https://redis.io/docs/latest/commands/set/) | TTL wpisów cache | testy cache, eksperyment `MISS` → `HIT` |
| [py-eureka-client](https://github.com/keijack/python-eureka-client), [Netflix Eureka — REST operations](https://github.com/Netflix/eureka/wiki/Eureka-REST-operations) | rejestracja usług i `do_service()` po nazwie logicznej | rejestr Eureki z czterema usługami `UP` |
| [Spring Cloud Gateway — Path](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway-server-webflux/request-predicates-factories/path-route-predicate-factory.html), [StripPrefix](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway-server-webflux/gatewayfilter-factories/stripprefix-factory.html) | dopasowanie tras i usunięcie prefiksu `/api` | `404` trasy a `404` zasobu, testy integracyjne |
| [RabbitMQ — AMQP 0-9-1 Model Explained](https://www.rabbitmq.com/tutorials/amqp-concepts), [Consumer Acknowledgements and Publisher Confirms](https://www.rabbitmq.com/docs/confirms), [Pika — BlockingConnection](https://pika.readthedocs.io/en/stable/modules/adapters/blocking.html) | exchange, kolejki i bindingi; ręczne `basic_ack`/`basic_nack`; połączenie z brokerem | eksperymenty buforowania i duplikatu |
| [Docker — Dockerfile reference](https://docs.docker.com/reference/dockerfile/), [Control startup order in Compose](https://docs.docker.com/compose/how-tos/startup-order/), [Persisting container data](https://docs.docker.com/get-started/docker-concepts/running-containers/persisting-container-data/), [Volumes](https://docs.docker.com/engine/storage/volumes/) | obrazy, `healthcheck` i `depends_on`, nazwane wolumeny SQLite | start `healthy`, trwałość po `down`/`up` |
| [HTTPX — QuickStart](https://www.python-httpx.org/quickstart/) | testy integracyjne przez rzeczywistą bramkę | 11 testów integracyjnych |

Opisy problemów, konfiguracji i weryfikacji dla poszczególnych źródeł znajdują się w sekcjach etapów w [docs/historia-labow.md](docs/historia-labow.md).

**Deklaracja AI.** Obaj autorzy korzystali z asystentów AI. Dawid Bajek — Claude Code (model Claude Sonnet 5.5) przy implementacji usług i testów, konfiguracji bramki i Compose, eksperymentach oraz dokumentacji. Krzysztof Dąbrowski — asystent AI przy objaśnianiu FastAPI i pytest, przykładach integracji, przeglądzie kodu i błędów, testach oraz dokumentacji. Kod i wyniki zweryfikowano przeglądem zmian, uruchomieniem testów jednostkowych i integracyjnych, żądaniami HTTP przez bramkę oraz kontrolą stanu kolejek i rejestru.
