# Software Factory za Java i Python backende

> 🇬🇧 English: [README.md](README.md) · korak po korak: [VODIC.md](VODIC.md)

Software factory za [Claude Code](https://claude.com/claude-code). Ti otvoriš GitHub issue
(tiket); agenti odluče da li vrijedi praviti, napišu specifikaciju, napišu kod i unit testove,
pokrenu `mvn verify`, pregledaju izmjenu, **podignu servis lokalno nad Postgresom, Keycloakom i
LocalStackom i pozovu endpointe**, i mergaju pull request kad je GitHub Actions zelen. Ti
odlučuješ samo ono što agenti eskaliraju.

Svaki tiket se testira, bez izuzetka: unit testovi za svaku klasu s logikom i zelen `mvn verify`
su uslov (gate), a lokalna provjera pokreće **matricu scenarija** iz specifikacije (happy path,
svaki failure path izazvan stvarno, edge slučajevi, zabranjeni prelazi, 401/403, side efekti) i
piše **dokaz** po scenariju — okidač, requeste, odgovore i svaki side efekt — koji factory objavi
na pull requestu; nema merge-a dok svi scenariji nisu ✅.

Pravi i **nove projekte** jednom naredbom:

```
/software-factory new identity java           Spring Boot servis sa svojom Postgres bazom
/software-factory new ui-service java proxy --calls identity   proxy/BFF iz proxy skeletona: bez baze, prosljeđuje na identity
/software-factory new pricing python          Python/FastAPI servis: mali starter + CLAUDE.md, bez skeletona
/software-factory new development dev         lokalni stack: docker compose, Keycloak, LocalStack, Postgres, aliasi
```

Svaki novi projekat dobije `CLAUDE.md`, privatni GitHub repo pod računom tvog tokena i (java)
GitHub Actions pipeline koji na svaki push pokreće unit testove. Paket `<bazni paket>.<ime>`
(setup pita; default `com.<tvoj korisnik>`).

## Instalacija (jednom po računaru)

Treba ti `git`, `gh`, `python3` ≥ 3.10, Java 17, Maven, Docker i Claude Code.

```bash
git clone https://github.com/indirkaric/software-factory.git
cd software-factory
```

```bash
./software-factory setup
```

Setup provjeri alate, zadrži GitHub token s kojim si klonirao (ili pita za novi), provjeri
njegove permisije ([GITHUB-PERMISSIONS.md](GITHUB-PERMISSIONS.md)), pita za folder projekata
(default `~/Desktop/projects`) i bazni paket novih servisa, i instalira `/software-factory`, `/software-factory-run` i
`sf-*` agente u Claude Code za svaki folder, plus `github` MCP server. Restartuj Claude Code.
Kasnije: `software-factory update` povuče novu verziju i reinstalira.

Ništa se ne instalira po servisu: prvi `/software-factory` u repou ga sam prikači (`factory/`
je van gita) i napiše `CLAUDE.md` ako ga repo nema.

Može ga koristiti bilo ko: klonira, pokrene `setup` sa svojim GitHub tokenom. Sve lično ostaje
kod njega: repoi idu na njegov račun, registar servisa je u njegovom development repou
(`platform.md`; dok ga nema, u `~/.config/software-factory/`), a u factory repo se nikad ne
piše, pa `update` uvijek prođe. Linux ili WSL (macOS nije testiran).

## Korištenje

```
/software-factory new development dev   jednom: lokalni stack (pa: dev-up)
/software-factory new invoice java      servis na Postgresu, registrovan u development repou
/software-factory new profile java --db mongo   … isto na MongoDB-u
/software-factory new pricing python    Python/FastAPI servis (ruff + pytest, pokrivenost >= 80 %)
/software-factory dodaj status fakturi: DRAFT, SENT, PAID   → otvori issue i napravi ga
/software-factory run                   svi otvoreni issue-i s labelom `factory`
/software-factory run 1                 issue #1 odmah (isto što i /software-factory-run 1)
/software-factory run 1 --ref ~/old/billing   … s lokalnim projektom kao primjerom
/software-factory issues                otvoreni issue-i i njihovi jobovi
/software-factory context               (ponovo) napiši CLAUDE.md iz koda
/software-factory retro                 nauči iz završenih jobova (i nakon svakog run-a)
/software-factory lessons               prihvati ili odbaci predložene lekcije
/software-factory stats                 first-pass, runde, ko vraća jobove, trend
/software-factory waiting               sve što čeka tebe, u svim servisima; odgovaraš odmah
```

**Referentni projekat** (opcionalno): lokalni projekat u kojem je posao već urađen; svi agenti
joba (intake, spec writer, builder, revieweri, verifier, approver) ga smiju čitati, nikad mijenjati.
Zadaješ ga s `--ref <putanja>` (`new … --ref`: za svaki job servisa; `run <n> --ref`: za taj job;
`--ref none`: bez njega) ili u samom issue-u: `Reference: <putanja>` ili `Koristi referentni
projekat <putanja>` u tekstu ili autorovim komentarima. `--ref` ima prednost. Putanja iz issue-a je
nepouzdan podatak: mora biti git projekat unutar `reference_roots` iz `factory/config.json`
(default: folder u kojem je servis), a ne sam servis. Spec writer citira fajlove kao `reference
<putanja> (flow|rules|shape)` i svaki korak toka i pravilo veže za kriterij prihvatanja ili
obrazloženo izuzeće; revieweri i approver provjeravaju diff prema tome. Build ne kreće dok se svi
citirani fajlovi ne kopiraju. Pravo čitanja daje `ref-hook` agenata, samo dok job traje. Imena,
paketi, headeri i URL-ovi se nikad ne kopiraju.

Možeš otvoriti više Claude Code sesija u istom repou i u svakoj raditi drugi tiket: svaki job
ima svoj git worktree i granu, a sesija "zauzme" job prije nego što radi na njemu.

## Tok jednog tiketa

```
issue ─► intake ─► spec ─► build ─► gate ─► review ─► verify ─► approve ─► merge
                                    mvn     code + api/db/  podigne       čeka GitHub
                                    verify  integration/    granu na      Actions pa
                                            security        dev stacku    squash merge
```

Prije gate-a fabrika sama mergea pomjereni base u branch (konflikt prvo ide builderu); runda
koja mijenja samo dokumentaciju dobija lakši gate, a runda u kojoj review blokira samo zbog
dokumentacije se ne broji. Najviše 3 takve runde. Ono što padne u zadnjoj rundi, ili što approver neće sam mergati (security,
migracije koje nisu aditivne, novi plugini, CI izmjene, breaking API), čeka tebe kao
`factory:needs-human` sa tačnim pitanjem na PR-u. Odgovoriš sa `/software-factory za #12: ...`
ili ga odobriš (`/software-factory odobri #12`). Promjenu prava ili šeme koju issue izričito
traži approver sam mergea.

## Šta ima novi Java servis

Spring Boot 3.2, Java 17: slojevi (controller → response creator → operation service →
validator → repository), `Check` provjere, globalni exception handler, Keycloak JWT (realm role
postaju `SCOPE_` authorities), headeri između servisa `service-communication-id`,
`correlation-id`, `user-id`, `BaseClient` nad WebClientom, read/write rutiranje baze, audit
entiteti, Liquibase, checkstyle, JaCoCo ≥ 80 % (instrukcije i linije; gate odbija manje),
`Dockerfile`, `docker-compose.yml` + `docker-compose.override.yml`, `permissions.txt` i
`.github/workflows/ci.yml`
(`mvn verify`, plus Liquibase update → rollback → update test za servise s bazom). Pravila su
u `templates/java/CLAUDE.md` i `.claude/skills/*`, uključujući S3/Azure storage i
korisnike/grupe/permisije/personal access tokene.

## Development repo

`docker-compose.yml` (Postgres :5432, Keycloak :8080, LocalStack :4566; Azurite i Redis na
zahtjev), realm `factory` sa grupama Administrator/Manager/Employee i korisnicima `admin`,
`manager`, `user`, `basic` (lozinka = ime), bucket
`factory-local`, i `dev-*` aliasi (`dev-up`, `dev-rebuild <servis>`, `dev-token`, `dev-psql`,
`dev-logs`, `dev-help`). Bez e2e testova. Detalji: `templates/dev/README.md`.

Ako ti već radi drugi stack na istim portovima, zaustavi ga ili promijeni `DB_PORT`,
`AUTH_PORT`, `AWS_PORT` u `development/.env`.

## Permisije

Servis u `permissions.txt` navodi Keycloak permisije koje provjerava (`READ-USER
Manager,Employee`); unit test pada ako kod provjerava permisiju koje tu nema. Kad npr. na
user servisu tražiš feature sa `READ-USER`, factory je sam doda u realm development repoa
(rola + client scope + grupa, kao u pravom realmu) za lokalnu provjeru, a nakon merge-a je
commita i pusha u development. Projekti su uvijek jedan pored drugog u istom folderu.

## Feature kroz više servisa

Kad feature traži izmjenu i u drugom servisu (`portal` treba novi endpoint u `users`), spec to
navede pod `## Other services` i factory **te pita**. Na "da" otvori issue i job u `../users`
na novoj grani `factory/<id>`; oba joba su jedan task. Testira se cijeli task: kad svi jobovi
prođu review, `verify` podigne svaki servis sa njegove grane, poveže ih međusobno, podigne i
servise koji ih pozivaju (sa njihovog `main`-a, da se vidi da li je nešto slomljeno), prođe
flow feature-a i smoke svih GET endpointa. Greška ide nazad samo servisu koji je kriv. Merge
ide redom: prvo pozvani servis, pa onaj koji ga poziva.

## Kroz sve servise: waiting i brief

`software-factory waiting` za svaki repo s `factory/` (projects dir, `config.json` `services`,
`platform.md` development repoa, `~/.cache/software-factory/repos/`, svaki repo koji je `attach`
vidio) izlista šta čeka tebe: `needs-human` (s razlogom eskalacije), `needs-info`, `DECIDE`
pitanja, preskočene lokalne provjere, predložene lekcije, retro koji čeka. Svaka stavka ima
preporuku i tačne komande; `/software-factory waiting` te pita i pokrene odgovor u pravom repou.
`software-factory brief` doda zaglavljene jobove, PR-ove s crvenim CI-jem ili konfliktom, zaostale
worktree-je i `sfv-*` kontejnere, trend po servisu, 3 najskuplja joba zadnjeg dana, i napiše
`~/.cache/software-factory/brief/latest.html` (+ `.json`). Factory ništa ne zakazuje: pokreni ga
dnevno iz crona (`0 8 * * 1-5 ~/.local/bin/software-factory brief`) ili kao zakazani task u Claude
desktopu. Merge ostaje automatski; ovo samo čita.

Factory lekcija viđena u 3+ joba (nije `done`) predloži se kao issue za software-factory (lekcija,
jobovi s dokazima, prijedlog izmjene): `job lessons issue <id> --dry-run` je pokaže, a na tvoje "da"
u `/software-factory lessons` se otvori i lekcija zapamti URL issue-a.

## Baza znanja (opciono)

Kad radi rag-service (`docker compose --profile dev up -d` u njegovom repou),
prihvaćene lekcije se indeksiraju i tamo (`config.json` `rag`). Prije svakog agenta `job next` napiše
`<job folder>/context-<agent>.md` sa par lekcija za taj job i tog agenta, umjesto cijelog
`factory/lessons.md`. `job rag status` ga pokaže, `job rag sync` (i svaki `job queue`) pošalje
lekcije prihvaćene dok je bio ugašen. Sve radi i bez njega: agenti tad čitaju `factory/lessons.md`.

## Paralelne sesije i portovi

Svaki job ima svoj worktree, granu, port (51000-51999, kao `--server.port`, nikad u kodu) i
bazu `sfv_<servis>_<job>`; svi dijele jedan Postgres/Keycloak/LocalStack. Lease fajlovi u
`~/.cache/software-factory/run` sprečavaju da dvije sesije uzmu isti port. Po završetku
provjere (i na kraju svakog runa, `verify gc`) app se gasi, port oslobađa, baza briše; ako je
factory sam podigao infrastrukturu, zadnji job je i gasi. Tuđi proces na portu se nikad ne
ubija. `factory/bin/verify ps` pokaže šta radi.

## Licenca

[GPLv3](LICENSE). Bazirano na zazencodes software-factory-claude-code-v2.
