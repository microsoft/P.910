# HITApp Server

This application provides the back-end for external crowdsourcing jobs. You create a project from a HIT template and a CSV
file; the server publishes one page per HIT, stores the participants' answers in a database, and lets you download them.
The HIT links can be posted on Amazon Mechanical Turk (AMT), Prolific, Clickworker or any other platform.

The server runs on one Linux virtual machine (VM) with Docker Compose.

## How it works

| Container | What it does |
|---|---|
| `frontend` | nginx. Serves HTTPS on port 443 and redirects port 80 to it. The admin pages need a password (`front-end/.htpasswd`); the HIT pages, the verification page (`/v/`) and the answer API are public. |
| `api` | The FastAPI application in `api/`. Creates HITs, stores answers and writes the answer CSV files. |
| `dbx` | PostgreSQL 17. Created by `db/sql/init-db.sh` on first start. |

Data on the VM, inside the `hitapp_server` folder:

| Folder | Content |
|---|---|
| `postgres-data/` | The database files. |
| `static/` | Uploaded project templates and CSV files (`projects/`), one page per HIT (`hits/`) and generated files to download (`downloads/`). These are not in the database. |
| `db-backups/` | Database backups made by `backup_database.sh`. |
| `nginx-logs/` | nginx access and error logs. Rotate them; see [Logs](#logs). |

## Requirements

* A Linux VM with a DNS name. The steps below use Ubuntu 24.04 or later.
* Ports 80 and 443 open to the internet.
* A TLS certificate for the DNS name. The admin pages use HTTP Basic authentication, so they must only be served over HTTPS.
* [Docker Engine](https://docs.docker.com/engine/install/ubuntu/) with the [Compose plugin](https://docs.docker.com/compose/install/).

## Set up a new server

Run these steps on the VM.

1. Clone the repository:

	```bash
	git clone https://github.com/microsoft/P.910
	cd P.910/hitapp_server
	```

2. Copy `.env.template` to `.env`, change both passwords in it, set `PUBLIC_BASE_URL` to the address of the server, for
	example `https://study.example.org`, and make the file readable only by you:

	```bash
	cp .env.template .env
	nano .env    # set POSTGRES_PASSWORD, APP_DB_PASS and PUBLIC_BASE_URL
	chmod 600 .env
	```

3. Download jQuery and Bootstrap, and write the HTML pages from their templates:

	```bash
	bash download_assets.sh
	cd configure
	bash setup_ubuntu.sh
	cd ..
	```

	`setup_ubuntu.sh` installs `yq` and `jq`, then fills in the `*.template` files with the paths in
	`configure/configs/online.yaml`. Ubuntu releases before 24.04 have no `yq` package; there, run
	`sudo apt-get install -y python3-yaml python3-requests` and `python3 configure.py -c configs/online.yaml` in `configure/`
	instead. See [configure/README.md](configure/README.md) for other systems.

4. Create the admin login. Use a long random password, for example one from
	`openssl rand -base64 18`, and keep it in a password manager. `openssl passwd` asks for the password and stores it as a
	salted SHA-512 hash (`-6`):

	```bash
	printf 'admin:%s\n' "$(openssl passwd -6)" > front-end/.htpasswd
	chmod 640 front-end/.htpasswd
	sudo chown root:101 front-end/.htpasswd
	```

	nginx reads this file for every admin request with group 101, the `nginx` group of its image, so the file must belong to
	that group. Create it before the first start. If it does not exist, Docker creates a folder with its name and every admin
	page fails.

5. Put the TLS certificate on the VM as `/etc/cert/hitapp.pem`: one PEM file with the certificate chain and its private key.
	Make it readable only by root, because it contains the private key: `sudo chmod 600 /etc/cert/hitapp.pem`. nginx reads
	it as root when it starts. The `frontend` container mounts `/etc/cert` read-only. To use another file name, change
	`ssl_certificate` and `ssl_certificate_key` in `front-end/nginx.conf`.

	For a quick test without a real certificate, you can create a self-signed one:

	```bash
	sudo mkdir -m 700 -p /etc/cert
	openssl req -x509 -nodes -newkey rsa:2048 -days 30 -subj "/CN=localhost" -keyout key.pem -out cert.pem
	cat cert.pem key.pem | sudo tee /etc/cert/hitapp.pem > /dev/null
	sudo chmod 600 /etc/cert/hitapp.pem
	rm cert.pem key.pem
	```

6. Create the data folders and start the server:

	```bash
	mkdir -p postgres-data db-backups
	sudo docker compose up -d --build
	```

7. Open `https://<your DNS name>/index.html` and log in with the user and password from step 4.
	New projects get HIT URLs that start with `PUBLIC_BASE_URL`. If you left it empty, the server uses the address of the admin
	page that creates the project, so then always open the admin pages with the DNS name, not the IP address or `localhost`.

## Settings for your installation

No host name is written in the code. These are the values tied to an installation:

| Setting | Where | What to do |
|---|---|---|
| Database passwords | `.env`: `POSTGRES_PASSWORD`, `APP_DB_PASS` | Required. Set your own (step 2). |
| Admin user and password | `front-end/.htpasswd` | Required. Create it (step 4). |
| TLS certificate | Host folder `/etc/cert` (mounted in `docker-compose.yml`) and file name `hitapp.pem` (`ssl_certificate` and `ssl_certificate_key` in `front-end/nginx.conf`) | Required. Put the certificate at `/etc/cert/hitapp.pem`, or change the folder in `docker-compose.yml` and the file name in `front-end/nginx.conf` (step 5). |
| Host name in HIT URLs | `.env`: `PUBLIC_BASE_URL`, for example `https://study.example.org` | Recommended (step 2). When it is empty, the address of the admin page that creates the project is used (step 7). |
| Security policy of the HIT pages | `.env`: `HIT_CSP` (`relaxed` or `strict`, default `relaxed`) | Optional. See [HIT page security policy](#hit-page-security-policy). |
| Ports | `ports` of `frontend` in `docker-compose.yml`: 80 and 443 | Optional. |
| Largest upload | `client_max_body_size 20M` in `front-end/nginx.conf` | Optional. Raise it for larger templates or CSV files. |
| Answer limits | `client_max_body_size 256k` in `location /api/answers/` of `front-end/nginx.conf`, and `MAX_ANSWER_FIELDS` (500 fields), `MAX_FIELD_VALUE_LENGTH` (100,000 characters) and `MAX_ID_LENGTH` (255 characters) in `api/main.py` | Optional. Larger answers get HTTP 413. Raise them only for templates that submit more data. |
| Public request limits | `limit_req_zone` and `limit_conn_zone` in `front-end/nginx.conf`: for each client IP address 10 requests a second (bursts of 30) to the public API and HIT pages, 1 answer a second (bursts of 20) and 20 open connections | Optional. Clients over a limit get HTTP 429. Raise the limits if many participants share one IP address. |
| Admin request limit | `zone=admin` in `front-end/nginx.conf`: 5 requests a second per IP address (bursts of 50), shared by admin pages, API, downloads and project files | Counts all admin requests, not just failed logins. Excess requests get HTTP 429. Behind a CDN or proxy, clients may share the same IP address as seen by nginx. |
| Backup retention | `-mtime +30` in `backup_database.sh` (30 days) | Optional. |
| jQuery and Bootstrap | Versions and URLs in `download_assets.sh` and, for the AMT page, `configure/configs/online.yaml` | Optional. |

## HIT page security policy

nginx sends a Content-Security-Policy header with every HIT page. `HIT_CSP` in `.env` selects one of two policies:

| `HIT_CSP` | File | Use it when |
|---|---|---|
| `relaxed` (default) | `front-end/hit-csp-relaxed.conf` | Any HIT template. Scripts are not restricted; framing the HIT pages, plugins and changing the base URL are blocked. The templates in `../src/template` need this policy. |
| `strict` | `front-end/hit-csp-strict.conf` | Every `<script>` tag of your HIT template has `nonce="csp_nonce_token"`, no script is loaded from a CDN and there are no inline event handlers such as `onclick="..."`. Scripts then run only from this server or with the nonce that nginx writes into each page, which limits the damage of injected markup. |

Only the template's own `csp_nonce_token` markers, written in lower case, get the nonce. When the HIT pages are created, the
server changes the marker in any other letter case, and the marker in CSV values and key/value pairs, to `csp-nonce-token`,
so injected markup cannot use it.

The policy applies to existing HIT pages too, so switch to `strict` only when all projects that are still running use such
templates. After changing `HIT_CSP`, apply it with:

```bash
sudo docker compose up -d frontend
```

## Cookie and browser storage notice

On their first visit, participants see a short notice at the top of the HIT page: the page stores a few items in their
browser that are needed to run the study, they are not used for advertising or tracking, and participants who do not agree
should close the page and return the task. The task stays usable below the notice. **OK** hides it for about 6 months.

The HIT pages store:

| Item | Where | Kept for | Purpose |
|---|---|---|---|
| `w_id` | Cookie and local storage | 4 weeks | A random ID, only when the platform does not pass a worker ID, so that the same task is not shown twice. |
| Study progress | Local storage | 30 minutes to 30 days, set in the template's config | Session, qualification, training and setup status, and the number of tasks done. |
| `storage_notice` | Local storage | About 6 months | The participant has seen the notice. |

The notice text is in `api/res/frame_template.html.template` (element `storage_notice`). After changing it, increase
`STORAGE_NOTICE_VERSION` in the same file so that participants see the new text, and run the configure step (step 3 of
[Set up a new server](#set-up-a-new-server)). The notice is part of the generated HIT pages, so it appears in projects created
after the change. Depending on where your participants live, you may also need to link a privacy notice from it.

## Backups

The database and the `static/` folder are both needed to restore a server.

1. `backup_database.sh` writes a compressed `pg_dump` of the application database to `db-backups/backup_<date>_<time>.sql.gz`
	and deletes backups older than 30 days. Only root can read the backups. It calls `docker`, so run it as root.
	It reads the database user and name from the running `dbx` container. Add this line to root's crontab
	(`sudo crontab -e`) to run it every night:

	```bash
	0 2 * * * cd /path/to/hitapp_server && ./backup_database.sh
	```

2. Archive the `static/` folder as well, for example:

	```bash
	tar -czf static_$(date +%Y%m%d_%H%M%S).tar.gz static front-end/static
	```

Copy both files to storage outside the VM. They contain the participants' answers and worker IDs.

## Logs

nginx writes `nginx-logs/access.log` and `nginx-logs/error.log` (level `warn`). Docker does not limit the size of these files,
and the access log contains IP addresses and the HIT URLs with the participants' worker IDs. Rotate them with logrotate: create
`/etc/logrotate.d/hitapp-nginx` with the path of your `hitapp_server` folder, for example to keep 14 days:

```
/path/to/hitapp_server/nginx-logs/*.log {
	daily
	rotate 14
	compress
	delaycompress
	missingok
	notifempty
	sharedscripts
	postrotate
		docker exec front-end nginx -s reopen >/dev/null 2>&1 || true
	endscript
}
```

`sudo logrotate -d /etc/logrotate.d/hitapp-nginx` shows what it would do without changing anything. The `api` and `dbx`
containers log to Docker; set `log-opts` in `/etc/docker/daemon.json` to limit those logs.

## Move to a new VM

1. Set up the new server as described in [Set up a new server](#set-up-a-new-server).
2. On the old server, stop the API with `sudo docker stop api` so that no answer arrives after the backup, then make a
	database backup and a `static/` archive as in [Backups](#backups). Copy both to the new server's `hitapp_server` folder.
3. Restore the database:

	```bash
	sudo ./restore_database.sh backup_<date>_<time>.sql.gz
	```

	The script stops the `api` container, replaces the application database with the backup, applies every script in
	`db/sql/migrations` and starts `api` again. It asks for confirmation first.

4. Restore the files:

	```bash
	tar -xzf static_<date>_<time>.tar.gz
	```

If the new VM has another DNS name, set `PUBLIC_BASE_URL` in its `.env` to the new name. Projects created on the old
server keep the old name in their HIT URLs (the links posted on the crowdsourcing platform), and projects created before
`PUBLIC_BASE_URL` existed also in the HIT list links on their project page. The HIT pages use relative links, and so do the
HIT list links of newer projects and every answer download link; export the answers again to update an old one.

## Upgrade a server that runs an older version

This version keeps the database in `postgres-data/` instead of a Docker volume and adds database migrations, so move the data
with a backup:

1. Update the code with `git pull`, then stop only the API with `sudo docker stop api` to prevent new submissions while
	leaving `dbx` running. Back up the database with `sudo ./backup_database.sh`, then copy the backup and the `static/` folder
	somewhere safe.
	`git pull` stops if you changed files that this version removes (`front-end/.htpasswd`, `docker-compose-sec.yml`,
	`front-end/nginx.conf.sec`). Move them aside, pull again, and move `front-end/.htpasswd` back; it is no longer part of
	the repository.
2. Stop the server with `sudo docker compose down`.
3. Follow steps 3 to 6 of [Set up a new server](#set-up-a-new-server). Keep your `.env`. The database is created again,
	empty, in `postgres-data/`; the old database volume is no longer used but is kept.
4. Restore the backup with `sudo ./restore_database.sh`, as in [Move to a new VM](#move-to-a-new-vm).
5. When the restored server works, remove the old database volume. It is named after the folder, normally
	`hitapp_server_dev_data2` (`sudo docker volume ls` lists it):

	```bash
	sudo docker volume rm hitapp_server_dev_data2
	```

Changes that affect existing installations:

* HTTPS is required. `docker-compose.yml` and `front-end/nginx.conf` replace `docker-compose-sec.yml` and `front-end/nginx.conf.sec`.
* The repository no longer contains an admin login. Create your own `front-end/.htpasswd` as in step 4. An existing file keeps
	working; create it again as in step 4 to get the stronger hash.
* Admin requests go to `/api/admin/...` and need the admin login; HIT pages, answers and the verification page stay public.
* HIT pages get a Content-Security-Policy. The default (`HIT_CSP=relaxed`) keeps existing HIT pages and templates working; see
	[HIT page security policy](#hit-page-security-policy).
* HIT pages of new projects show a cookie and browser storage notice; see
	[Cookie and browser storage notice](#cookie-and-browser-storage-notice).
* The host name in the HIT URLs of new projects comes from `PUBLIC_BASE_URL` in `.env`, or from the admin request that creates
	the project. Add `PUBLIC_BASE_URL` to your `.env`.
* The answer endpoint rejects invalid answers (HTTP 400) and answers beyond the
	[answer limits](#settings-for-your-installation) (HTTP 413). nginx applies separate rate limits to public and admin
	requests (HTTP 429).
	HIT pages of new projects ask participants to submit again when an answer could not be sent.
* New database migrations (`2026-12-21_answers_lookup_index.sql`, `2026-12-22_answers_require_ids.sql`) add indexes and a check
	for new answers. `restore_database.sh` applies them.
* The offline configuration (`docker-compose-offline.yml`, `configure/configs/offline.yaml`) was removed.
* The database runs on PostgreSQL 17 instead of 14, which gets no more updates since November 2026. The steps above restore the
	backup into the new database.
* nginx logs at level `warn` instead of `debug`. Rotate `nginx-logs/` as described in [Logs](#logs).

## Stop the server

```bash
sudo docker compose down
```

The data stays in `postgres-data/` and `static/`. Delete those folders to remove it.

## Troubleshooting

* **`Role "docker" does not exist`**: `init-db.sh` runs only when `postgres-data/` is empty. Run it in the `dbx` container:

	```bash
	sudo docker exec -it dbx bash /docker-entrypoint-initdb.d/init-db.sh
	```

* **Every answer submission fails after an upgrade**: the migrations in `db/sql/migrations` were not applied. Each file explains how
	to run it; `restore_database.sh` applies all of them.
* **The `frontend` container keeps restarting**: check that `/etc/cert/hitapp.pem` exists and that `front-end/.htpasswd` is a file,
	then read `nginx-logs/error.log`.
* **`invalid command \restrict` during a restore**: backups made by PostgreSQL 14.19, 17.6 or later contain `\restrict` lines,
	which need `psql` 17.6 or later in the `dbx` container. Update the database image with `sudo docker compose pull dbx` and start
	it again.
* **`dbx` keeps restarting with `database files are incompatible with server`**: `postgres-data/` was created by PostgreSQL 14,
	for example by a test installation of this version before it moved to PostgreSQL 17, which cannot open it. Set
	`image: postgres:14-alpine` for `dbx` in `docker-compose.yml` again, start the server and back up the database with
	`backup_database.sh`. Stop the server, move `postgres-data/` aside, undo the image change, start the server and restore the
	backup with `restore_database.sh`.
