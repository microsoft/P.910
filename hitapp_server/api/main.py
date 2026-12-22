"""
/*---------------------------------------------------------------------------------------------
*  Copyright (c) Microsoft Corporation. All rights reserved.
*  Licensed under the MIT License. See License.txt in the project root for license information.
*--------------------------------------------------------------------------------------------*/
@author: Babak Naderi
"""

from fastapi import FastAPI,  Response, Request,  status, BackgroundTasks, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi import Form
from fastapi.staticfiles import StaticFiles
from psycopg2.extras import RealDictCursor, execute_values
from psycopg2.pool import ThreadedConnectionPool
import time,random
import threading
import hashlib
import ipaddress
import math
import uuid
import aiofiles
import os
import re
from jinja2 import Template
import csv
import json
from shutil import copyfile
from fastapi.responses import RedirectResponse, JSONResponse
from pathlib import Path
from urllib.parse import urlparse, urlencode, quote
from datetime import datetime
import pandas as pd
from fastapi import File, UploadFile
from bs4 import BeautifulSoup
from contextlib import contextmanager, suppress
from typing import List

app = FastAPI()


BASE_DIR = Path(__file__).resolve().parent
app.mount("/static", StaticFiles(directory=Path(BASE_DIR, "static")), name="static")

DB_POOL_MAX_CONNECTIONS = 10
# How long a request waits for a free database connection before it gets HTTP 503.
DB_POOL_WAIT_SECONDS = 10
# PostgreSQL cancels a statement that runs longer, so one slow query cannot hold a connection indefinitely.
DB_STATEMENT_TIMEOUT_MS = 30000


def read_public_base_url(value):
    """
    Validate the PUBLIC_BASE_URL setting.

    :param value: The setting, for example 'https://study.example.org', or an empty string when it is not set.
    :return: The URL without a trailing slash, or '' when the setting is empty.
    :raises RuntimeError: When the value is not an http(s) URL with a host name and without a path, query or fragment.
    """
    value = (value or '').strip().rstrip('/')
    if not value:
        return ''
    parsed = urlparse(value)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.path or parsed.query or parsed.fragment:
        raise RuntimeError(f"PUBLIC_BASE_URL must look like https://study.example.org, not {value!r}")
    return value


# Public address of the server; HIT URLs of new projects start with it. See README.md, "Settings for your installation".
PUBLIC_BASE_URL = read_public_base_url(os.environ.get('PUBLIC_BASE_URL'))

while True:
    try:
        print("***************try to connect************")
        now = datetime.now()

        current_time = now.strftime("%H:%M:%S")
        print("Current Time =", current_time)


        db_pool = ThreadedConnectionPool(minconn=1, maxconn=DB_POOL_MAX_CONNECTIONS, host=os.environ['POSTGRES_SERVER'],
                                port=os.environ['POSTGRES_PORT'],
                                dbname=os.environ['APP_DB_NAME'],
                                user=os.environ['APP_DB_USER'],
                                password=os.environ['APP_DB_PASS'],
                                cursor_factory=RealDictCursor,
                                options=f'-c statement_timeout={DB_STATEMENT_TIMEOUT_MS}')

        print('connected to database')
        break
    except Exception as error:
        print("Connection failed")
        print(error)
        time.sleep(2)


# ThreadedConnectionPool.getconn() fails at once when all connections are in use; this semaphore makes
# callers wait for a free connection instead.
_db_slots = threading.BoundedSemaphore(DB_POOL_MAX_CONNECTIONS)


def acquire_db_slot():
    """
    Wait until one of the DB_POOL_MAX_CONNECTIONS database connections is free and reserve it.

    :raises HTTPException: 503 when no connection becomes free within DB_POOL_WAIT_SECONDS.
    """
    if not _db_slots.acquire(timeout=DB_POOL_WAIT_SECONDS):
        raise HTTPException(status_code=503, detail="The server is busy. Please try again.")


@contextmanager
def db_cursor():
    """
    Check out a database connection from the pool and provide a cursor.

    Waits for a free connection (see acquire_db_slot) instead of failing when all are in use.
    Guards against a connection being returned to the pool in an aborted or
    idle-in-transaction state: on success the cursor is closed and the transaction committed, on any error the
    transaction is rolled back, and the connection is always returned to the pool. Further cursors of the same
    transaction, such as server-side cursors from cursor.connection.cursor(name=...), must be closed inside the
    context, because psycopg2 cannot close a server-side cursor after the transaction ends.
    Synchronous: async code uses run_in_db_thread.

    :return: A psycopg2 cursor for use within the context.
    """
    acquire_db_slot()
    try:
        connection = db_pool.getconn()
        try:
            cursor = connection.cursor()
            try:
                yield cursor
                cursor.close()
                connection.commit()
            except Exception:
                if not cursor.closed:
                    # Keep the original error even if closing the cursor fails too.
                    with suppress(Exception):
                        cursor.close()
                connection.rollback()
                raise
        finally:
            db_pool.putconn(connection)
    finally:
        _db_slots.release()


async def run_in_db_thread(work, *args):
    """
    Run work(cursor, *args) with a cursor of one transaction (see db_cursor) in a worker thread.

    The wait for a free connection, every statement, also one that waits for a lock, and the commit happen in the
    worker thread, so the event loop keeps serving other requests meanwhile.

    :param work: A function that takes a cursor and args.
    :param args: Further arguments of work.
    :return: What work returns.
    """
    def run():
        """Call work in one transaction."""
        with db_cursor() as cursor:
            return work(cursor, *args)

    return await run_in_threadpool(run)


CSRF_PROTECTED_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_DEFAULT_PORTS = {'http': 80, 'https': 443}


def normalized_origin(url):
    """
    Return the origin of url as (scheme, hostname, port), with the scheme's default port filled in.

    :param url: An absolute http(s) URL, for example an Origin or Referer header value.
    :return: The origin tuple, or None if url is not an absolute http(s) URL with a valid port.
    """
    try:
        parsed = urlparse(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not hostname:
        return None
    return scheme, hostname, port or _DEFAULT_PORTS[scheme]


@app.middleware("http")
async def csrf_origin_guard(request: Request, call_next):
    """
    Block cross-origin state-changing requests to admin endpoints (CSRF defense).

    The admin surface is protected only by HTTP Basic auth, which browsers re-send automatically,
    so admin mutations need an origin check. For POST/PUT/PATCH/DELETE requests whose path starts
    with '/admin/', if an Origin or Referer header is present it must resolve to a host that matches
    the request Host; a mismatch, or an opaque/unparseable origin (e.g. "Origin: null" from a
    sandboxed form), is rejected with 403. Requests carrying neither header (same-origin edge cases or
    non-browser API clients, which are not a CSRF vector) are allowed through. The scheme, host name and
    port must all match; the server's own origin comes from the X-Forwarded-Proto and X-Forwarded-Host
    headers set by nginx (falling back to the request scheme and Host), and default ports are filled in
    on both sides.

    :param request: The incoming request.
    :param call_next: The next handler in the middleware chain.
    :return: The downstream response, or a 403 JSON response for a blocked cross-origin request.
    """
    if request.method in CSRF_PROTECTED_METHODS and request.url.path.startswith('/admin/'):
        source = request.headers.get('origin') or request.headers.get('referer')
        host = request.headers.get('x-forwarded-host') or request.headers.get('host')
        if source and host:
            scheme = request.headers.get('x-forwarded-proto') or request.url.scheme
            server_origin = normalized_origin(f'{scheme}://{host}')
            if server_origin is None or normalized_origin(source) != server_origin:
                return JSONResponse(status_code=403, content={'detail': 'Cross-origin request blocked.'})
    return await call_next(request)


@app.get("/")
async def root():
    """Return the service welcome message."""
    return {"message": "Welcome to the HIT App server."}


@app.get("/version")
def version():
    """Return the API version."""
    return {'version': '0.1'}


def public_api_base(request):
    """
    Return the absolute URL of the API, for links that are used outside this server such as HIT URLs.

    Uses PUBLIC_BASE_URL when it is set. Otherwise uses the scheme and host of this admin request, which nginx
    forwards in X-Forwarded-Proto and X-Forwarded-Host; the Referer header is never used.

    :param request: The admin request, for example the one that creates a project.
    :return: For example 'https://study.example.org/api'.
    """
    if PUBLIC_BASE_URL:
        return f'{PUBLIC_BASE_URL}/api'
    scheme = request.headers.get('x-forwarded-proto') or request.url.scheme
    host = request.headers.get('x-forwarded-host') or request.headers.get('host')
    return f'{scheme}://{host}/api'


@app.post("/upload-test")
async def upload_test(request: Request) -> Response:
    """
    Drain the request body and return 204.
    Send as: Content-Type: application/octet-stream
    """
    async for _ in request.stream():   # consume without storing
        pass
    return Response(status_code=204)


@app.post("/admin/projects")
async def create_project(response: Response,
                         request: Request,
                         background_tasks: BackgroundTasks,
                         html_template: UploadFile = File(...),
                         csv_variables: UploadFile = File(...),
                         project_name: str = Form(...),
                         num_assignment: int = Form(...),
                         platform: str = Form(...),
                         kv_key: List[str] = Form([]),
                         kv_value: List[str] = Form([])):
    """
    Store uploaded HTML/CSV and project settings; queue HIT creation.

    Save the uploads under a unique hashed name, insert the project as CREATING, and redirect to its
    status page. kv_key/kv_value pairs are applied to every HIT like constant CSV columns.
    num_assignment caps the answers per HIT served by random_hit; platform selects the HIT URL
    format and the publishing page ('PL' for Prolific).
    """
    api_base = public_api_base(request)
    # extra key/value pairs from the UI, applied to every HIT like constant CSV columns
    extra_columns = {}
    for k, v in zip(kv_key, kv_value):
        k = k.strip()
        if k:
            extra_columns[k] = v
    hash_name = int(hashlib.sha256((project_name + uuid.uuid4().hex).encode('utf-8')).hexdigest(), 16) % 10**15

    out_file_path_html = f"{BASE_DIR}/static/projects/{hash_name}.html"
    out_file_path_csv = f"{BASE_DIR}/static/projects/{hash_name}.csv"

    #store html file
    async with aiofiles.open(out_file_path_html, 'wb') as out_file:
        content = await html_template.read()  # async read
        await out_file.write(content)  # async write

    # store csv file
    async with aiofiles.open(out_file_path_csv, 'wb') as out_file:
        content = await csv_variables.read()  # async read
        await out_file.write(content)  # async write

    project_id = await run_in_db_thread(insert_project, project_name, out_file_path_html, out_file_path_csv,
                                        num_assignment, platform)
    background_tasks.add_task(create_hits, project_id, hash_name, out_file_path_html, out_file_path_csv, platform,
                              api_base, extra_columns)
    #return {"message":f"done: {project_id}"}
    res = RedirectResponse(f'../../project_status.html?id={project_id}')
    res.status_code = status.HTTP_302_FOUND
    return res


def insert_project(cursor, project_name, html_template_path, input_csv_path, num_assignment, platform):
    """
    Insert a project in status CREATING (see create_project).

    :param cursor: A cursor of the transaction (see run_in_db_thread).
    :return: The id of the new project.
    """
    cursor.execute("""INSERT INTO "Projects"(name, html_template_path, input_csv_path, n_assignment, status, platform) VALUES(%s, %s, %s, %s, %s, %s) RETURNING id""",
                   (project_name, html_template_path, input_csv_path, num_assignment, "CREATING", platform))
    return cursor.fetchone()['id']


def generate_hit_id(row):
    """Return a randomized SHA-256 identifier from a CSV row's string values."""
    flatten_row = ''.join(row.values())+str(random.randint(1000, 9999))
    return hashlib.sha256(flatten_row.encode()).hexdigest()


_UPLOADED_TEMPLATE_VAR = re.compile(r'\$\{([^${}]*)\}')
# nginx replaces this marker with the per-request nonce of HIT_CSP=strict (front-end/nginx.conf). Its sub_filter
# matches regardless of case, so every other spelling of the marker is defused too.
_CSP_NONCE_MARKER = 'csp_nonce_token'
_CSP_NONCE_MARKER_ANY_CASE = re.compile(re.escape(_CSP_NONCE_MARKER), re.IGNORECASE)
_CSP_NONCE_DEFUSED = 'csp-nonce-token'


def get_customized_html(template_text, row):
    """
    Substitute ${key} placeholders in an uploaded HIT template using ONLY the provided keys
    (CSV columns + key/value pairs, i.e. the 'row' dict).

    This is a plain string replacement with no template-engine evaluation, so an uploaded
    template cannot execute server-side code (prevents template injection / RCE). A ${...}
    whose key is not provided renders as empty, matching the previous behaviour for
    undefined variables.

    Only the template's own csp_nonce_token markers are kept. A marker in any letter case that a substituted value
    contains or forms with its neighbours becomes csp-nonce-token, so injected markup never gets the HIT_CSP=strict
    nonce.

    :param template_text: The raw uploaded HIT template text.
    :param row: Dict of substitution values (CSV columns merged with key/value pairs).
    :return: The template text with ${key} placeholders replaced.
    """
    def repl(match):
        """Return the row value for one ${key} match, or an empty string."""
        key = match.group(1).strip()
        value = row.get(key)
        return str(value) if value is not None else ''
    # The marker has no prefix that is also its suffix, in any letter case, so no new marker can span the ones kept
    # between the parts.
    parts = template_text.split(_CSP_NONCE_MARKER)
    return _CSP_NONCE_MARKER.join(
        _CSP_NONCE_MARKER_ANY_CASE.sub(_CSP_NONCE_DEFUSED, _UPLOADED_TEMPLATE_VAR.sub(repl, part)) for part in parts)


def get_script_hashes(html_content, script_ids):
    """
    Hash the scripts with the given ids, parsing html_content once.

    :param html_content: The generated HIT page.
    :param script_ids: Ids of the <script> tags to hash.
    :return: The SHA-256 hex digest of each script's stripped text, in script_ids order; None for an id
        without a <script> tag.
    """
    soup = BeautifulSoup(html_content, "html.parser")
    digests = []
    for script_id in script_ids:
        script_tag = soup.find("script", id=script_id)
        if script_tag is None:
            digests.append(None)
            continue
        # .string is None for an empty <script> tag
        script_content = (script_tag.string or "").strip()
        digests.append(hashlib.sha256(script_content.encode()).hexdigest())
    return digests


async def create_hits(project_id, project_name, html_template, input_csv, platform, api_base, extra_columns=None):
    """
    Write task HTML and publishing files from html_template and input_csv paths.

    Runs in the background. Render one HIT page per CSV row (extra_columns override CSV columns of
    the same name), store the HITs under project_id with project_name as their type ID, and mark the
    project CREATED. The HIT URLs start with api_base (see public_api_base); the download links stored
    for the admin pages are relative. For platform 'PL' (Prolific) the URL list has no header row and the
    Prolific description page is published.
    """
    ids =["js_part1", "js_part2", "js_part3"]
    print('start background task')
    config = {}
    config['hit_type_id'] = project_name
    config['project_id'] = project_id
    if platform == 'PL':
        postfix = 'campaign_id=prolific'
    else:
        postfix = 'assignmentId={0}&campaign_id=hit_app_server'
    with open(html_template, encoding="utf8") as f:
        hit_app_template_text = f.read()

    async with aiofiles.open(f'{BASE_DIR}/res/frame_template.html', 'r', encoding="utf8") as file:
        form_row = await file.read()
    form_template = Template(form_row)

    print('Start by create_hits...')
    hit_urls = []
    hit_records = []
    with open(input_csv, encoding="utf8") as csvfile:
        reader = csv.DictReader(csvfile)
        for row in reader:
            row = dict(row)
            if extra_columns:
                # key/value pairs override CSV columns of the same name
                row.update(extra_columns)
            hit_id = f'{config["hit_type_id"]}_{generate_hit_id(row)}'
            config['hit_id'] = hit_id

            config['html'] = get_customized_html(hit_app_template_text, row)
            config['platform'] = platform
            form_html = form_template.render(cfg=config)
            out_path = os.path.join(f'{BASE_DIR}/static/hits', hit_id + '.html')
            # Parsing the page takes tens of milliseconds; a worker thread keeps the API serving requests meanwhile.
            digests = await run_in_threadpool(get_script_hashes, form_html, ids)
            hashes = ''.join(f"sha256-{h};" for h in digests)

            form_html = form_html.replace("#hash_s_js_all#", hashes)
            async with aiofiles.open(out_path, 'w', encoding="utf8") as file:
                await file.write(form_html)
            config.pop('html', None)
            tmp_row = row.copy()
            tmp_row['hit_type_id'] = project_name
            inputs = {f"Input.{key}": val for key, val in tmp_row.items()}
            url = f'{api_base}/static/hits/{hit_id}.html?{postfix}'
            hit_urls.append({'url': url})
            hit_records.append((project_id, json.dumps(inputs), hit_id))
    csv_path = f'static/downloads/data_{project_name}.csv'
    html_path = f'static/downloads/AMT_{project_name}.html'
    # if platform == 'PL': header=false otherwise true
    await run_in_threadpool(write_dict_as_csv, hit_urls, f'{BASE_DIR}/{csv_path}',
                            header=False if platform == 'PL' else True)
    if platform == 'PL':
        copyfile(f'{BASE_DIR}/res/prolific_description.html', f'{BASE_DIR}/{html_path}')
    else:
        copyfile(f'{BASE_DIR}/res/HIT_app_rand_assignment.html', f'{BASE_DIR}/{html_path}')

    # Relative to the server, so the admin pages link them under whatever host name they are opened with.
    data_for_amt = {'csv': f'/api/{csv_path}',
            'html': f'/api/{html_path}'}

    # persist the HITs and finalize the project in one transaction, in a worker thread
    await run_in_db_thread(store_hits, project_id, hit_records, data_for_amt)


def store_hits(cursor, project_id, hit_records, data_for_amt):
    """
    Insert the HITs of project_id and mark the project CREATED with its download links (see create_hits).

    The HITs are inserted in batches of 1000 rows per statement.

    :param cursor: A cursor of the transaction (see run_in_db_thread).
    :param project_id: The project.
    :param hit_records: (project_id, inputs as JSON, hash_id) of each HIT.
    :param data_for_amt: The download links of the admin pages.
    """
    execute_values(cursor, """INSERT INTO "Hits"(project_id, inputs, hash_id) VALUES %s""", hit_records,
                   page_size=1000)
    cursor.execute("""UPDATE "Projects" SET  data_for_amt =%s, n_hits=%s, status=%s WHERE id =%s""",
                   (json.dumps(data_for_amt), len(hit_records), "CREATED", project_id))


@app.get("/admin/projects")
def list_project(request: Request, skip: int = 0, limit: int = 20):
    """Return newest-first projects with skip/limit pagination, without stored file paths."""
    projects = []
    with db_cursor() as cursor:
        cursor.execute("""SELECT * FROM "Projects" order by created_at DESC LIMIT %s OFFSET %s""", (limit, skip))
        for project in cursor.fetchall():
            project.pop('html_template_path', None)
            project.pop('input_csv_path', None)
            projects.append(project)
        return projects


@app.get("/admin/projects/{id}")
def get_project(request: Request, id: int):
    """Return the project record for id without stored file paths."""
    with db_cursor() as cursor:
        cursor.execute("""SELECT * FROM "Projects" where id =%s """, (str(id), ))
        project = cursor.fetchone()
        if project:
            project.pop('html_template_path', None)
            project.pop('input_csv_path', None)
        return {'project': project}

@app.get("/projects/{id}/random_hit")
def get_random_hit(request: Request, id: int, worker_id: str = None):
    """
    Redirect to a random HIT of project id that still needs answers.

    The worker is identified, in this order, by worker_id, the user_id or PROLIFIC_PID parameter of the link (names
    in any letter case, like the HIT page reads them) or the w_id cookie; when known, HITs this worker already
    answered are skipped. The other parameters of the link, such as STUDY_ID and SESSION_ID, are passed on to the
    HIT page, so it stores the answer under the same ids; user_id is set when the page would otherwise use another id.
    Return a message instead when the project does not exist or no HIT is available.

    The n_assignment limit is best effort: no HIT is reserved, so workers who open this link before anyone
    answers can be sent to the same HIT, and add_answer accepts each of their answers. The number of places
    on the crowdsourcing platform limits how many workers take part.

    Only answers stored for this project count. They are counted once per project in one grouped query, which the
    "Answers_project_hit_worker_idx" index serves, instead of once per HIT.
    """
    forwarded = [(key, value) for key, value in request.query_params.multi_items() if key.lower() != 'worker_id']
    link_ids = {key.lower(): value for key, value in reversed(forwarded) if value}
    if not worker_id:
        worker_id = link_ids.get('user_id') or link_ids.get('prolific_pid') or request.cookies.get('w_id')
    if 'campaign_id' not in link_ids:
        forwarded.append(('campaign_id', 'hit_app_server'))
    if 'assignmentid' not in link_ids and 'session_id' not in link_ids:
        forwarded.insert(0, ('assignmentId', '{0}'))
    if worker_id and worker_id != (link_ids.get('user_id') or link_ids.get('prolific_pid')):
        forwarded = [(key, value) for key, value in forwarded if key.lower() != 'user_id']
        forwarded.append(('user_id', worker_id))
    with db_cursor() as cursor:
        cursor.execute("""SELECT COUNT(*) FROM "Projects" WHERE id = %s""", (id,))
        project_exists = cursor.fetchone()['count'] > 0
        
        if not project_exists:
            return {"message": "Project not found."}
        
        skip_answered = ""
        if worker_id:
            skip_answered = """AND NOT EXISTS (
                                    SELECT 1 FROM "Answers" AS mine
                                    WHERE mine."ProjectId" = %(project_id)s AND mine."HITId" = h.hash_id
                                      AND mine."WorkerId" = %(worker_id)s)"""
        cursor.execute(f"""SELECT h.hash_id FROM "Hits" AS h
                            LEFT JOIN (SELECT "HITId", COUNT(*) AS answers FROM "Answers"
                                       WHERE "ProjectId" = %(project_id)s
                                       GROUP BY "HITId") AS counted ON counted."HITId" = h.hash_id
                            WHERE h.project_id = %(project_id)s
                              AND COALESCE(counted.answers, 0) <
                                  (SELECT n_assignment FROM "Projects" WHERE id = %(project_id)s)
                              {skip_answered}
                            ORDER BY RANDOM() LIMIT 1""", {'project_id': id, 'worker_id': worker_id})
        
        hit = cursor.fetchone()
        if hit:
            # Relative to /api/projects/{id}/random_hit, so the redirect stays on the host the worker opened.
            hit_url = f'../../static/hits/{hit["hash_id"]}.html?' + urlencode(forwarded, safe='{}', quote_via=quote)
            return RedirectResponse(hit_url)
        else:
            return {"message": "No available HITs for this worker."}


@app.get("/projects/{id}/answer_exists")
def answer_exists(id: int, hit_id: str, worker_id: str = None):
    """
    Check whether an answer already exists for a given HIT and worker within a project.

    Server-side replacement for the client localStorage duplicate check: a worker who has
    already submitted an answer for this HIT must not be allowed to answer it again.

    :param id: The project id.
    :param hit_id: The HIT identifier (matches "Answers"."HITId" / "Hits".hash_id).
    :param worker_id: The worker identifier (Prolific PID or local worker id).
    :return: A dict with "answered" (bool) and "count" (number of matching answers).
    """
    if worker_id is None or worker_id == "":
        return {"answered": False, "count": 0}
    with db_cursor() as cursor:
        cursor.execute(
            """SELECT COUNT(*) as count FROM "Answers"
               WHERE "ProjectId" = %s AND "HITId" = %s AND "WorkerId" = %s""",
            (id, hit_id, worker_id))
        result = cursor.fetchone()
        count = result['count']
        return {"answered": count > 0, "count": count}


@app.post("/admin/projects/{id}/answers/download")
def get_project_results(request: Request, id:int, background_tasks: BackgroundTasks):
    """Queue answer-CSV export for project id via background_tasks; return the request time."""
    request_time = datetime.now()
    print(f"Download requested for project {id} at {request_time}")
    background_tasks.add_task(create_ans_csv, id)
    return {"request_time": request_time.isoformat()}

async def create_ans_csv(project_id):
    """
    Write the answer CSV of project_id (see write_answers_csv) and update the project's answer link.

    The link is stored relative to the server, like the other download links.
    """
    print('start background task to create answer csv')
    ans_path = f'static/downloads/Batch_{project_id}.csv'
    rows, _ = await run_in_threadpool(write_answers_csv, project_id, f'{BASE_DIR}/{ans_path}')
    print(f"done writing {rows} answers to csv")
    
    db_now = await run_in_db_thread(store_answer_link, project_id, f'/api/{ans_path}')
    if db_now is None:
        print(f'No project with id={project_id}; nothing updated')
    else:
        print(f"[DB] answer_link_created_at = {db_now}")
    
    print("finished creating answer csv")


def store_answer_link(cursor, project_id, link):
    """
    Store link as the answer download of project_id (see create_ans_csv).

    :param cursor: A cursor of the transaction (see run_in_db_thread).
    :return: The time the database stored the link, or None when there is no such project.
    """
    cursor.execute("""UPDATE "Projects" SET  answer_link =%s, answer_link_created_at=NOW() WHERE "id"=%s RETURNING answer_link_created_at """,
                   (link, project_id))
    row = cursor.fetchone()
    return None if row is None else row['answer_link_created_at']


# Columns of one answer export. Real HIT templates submit a few hundred fields at most; answers with many
# made-up field names must not make the file grow by a column per name.
MAX_EXPORT_COLUMNS = 1000
_ANSWERS_OF_PROJECT = """SELECT * FROM "Answers" WHERE "ProjectId" = %s ORDER BY id"""


def joined_answer_rows(cursor, hits, report_skipped=False):
    """
    Yield one export row per answer: its columns, its answer fields and the inputs of its HIT, in that order.

    Answers with an unknown HITId are skipped, and the internal dedup_exempt flag is not exported.

    :param cursor: A cursor that has executed _ANSWERS_OF_PROJECT.
    :param hits: The inputs of each HIT of the project, by HIT id.
    :param report_skipped: Print a line for each skipped answer.
    :return: A generator of dicts.
    """
    for ans in cursor:
        ans_part = ans.pop('Answer') or {}
        ans.pop('dedup_exempt', None)
        inputs = hits.get(ans['HITId'])
        if inputs is None:
            if report_skipped:
                print(f"Skipping answer with unknown HITId {ans['HITId']}")
            continue
        yield {**ans, **ans_part, **inputs}


def export_cell(value):
    """
    Format one value of the answer export: empty for a missing value, otherwise escaped like escape_csv_formula.

    Times such as SubmitTime always get six decimals of seconds, as in exports made with pandas.

    :param value: The value from the database.
    :return: The value to write.
    """
    if value is None or (isinstance(value, float) and value != value):
        return ""
    if isinstance(value, datetime):
        return value.isoformat(sep=' ', timespec='microseconds')
    return escape_csv_formula(value)


def write_answers_csv(project_id, file_name):
    """
    Write the answers of project_id to file_name as CSV, reading them from the database in batches.

    Two passes over the answers in id order, each with a server-side cursor: the first collects the column names
    in the order they first appear, the second writes the rows. Memory use therefore does not grow with the number
    of answers. Both passes run in one read-only transaction that sees a single snapshot of the database, so an
    answer stored during the export is in neither pass. At most MAX_EXPORT_COLUMNS columns are written; further
    fields are left out, and the answers that had such fields are counted.
    Synchronous: call it with run_in_threadpool from async code.

    :param project_id: The project.
    :param file_name: The CSV file to write; it is replaced in one step (see write_csv_atomically).
    :return: (number of answers written, number of answers with fields left out).
    """
    with db_cursor() as cursor:
        # must be the first statement of the transaction
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cursor.execute("""SELECT inputs, hash_id FROM "Hits" where "project_id" = %s """, (project_id, ))
        hits = {hit['hash_id']: hit['inputs'] for hit in cursor.fetchall()}
        print(f"Project {project_id} has {len(hits)} hits")

        columns = {}
        answers_with_left_out = 0
        with cursor.connection.cursor(name='answer_export_columns') as answers:
            answers.execute(_ANSWERS_OF_PROJECT, (project_id, ))
            for row in joined_answer_rows(answers, hits):
                left_out = False
                for name in row:
                    if name in columns:
                        continue
                    if len(columns) < MAX_EXPORT_COLUMNS:
                        columns[name] = None
                    else:
                        left_out = True
                answers_with_left_out += left_out
        if answers_with_left_out:
            print(f"Export of project {project_id}: {answers_with_left_out} answers have fields beyond the first "
                  f"{MAX_EXPORT_COLUMNS} columns; these fields were left out")

        written = 0

        def write_rows(file):
            """Write the header and one line per answer to file."""
            nonlocal written
            writer = csv.DictWriter(file, fieldnames=list(columns), restval="", extrasaction='ignore',
                                    lineterminator=os.linesep)
            writer.writeheader()
            with cursor.connection.cursor(name='answer_export_rows') as answers:
                answers.execute(_ANSWERS_OF_PROJECT, (project_id, ))
                for row in joined_answer_rows(answers, hits, report_skipped=True):
                    writer.writerow({name: export_cell(value) for name, value in row.items() if name in columns})
                    written += 1

        write_csv_atomically(file_name, write_rows)
    return written, answers_with_left_out


_FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')
_PLAIN_NUMBER = re.compile(r'[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?')


def escape_csv_formula(value):
    """
    Neutralize spreadsheet formula injection in exported CSV cells.

    A cell whose value begins with '=', '+', '-', '@', TAB or CR can be executed as a formula
    when the exported CSV is opened in Excel/Sheets. Prefixing such string values with a single
    quote makes the spreadsheet treat them as text. Plain numbers such as '-1' or '+3' are not
    formulas and stay unchanged, so ratings and other numeric answers keep their values.

    :param value: The cell value.
    :return: The value, prefixed with a single quote if it could be interpreted as a formula.
    """
    if isinstance(value, str) and value and value[0] in _FORMULA_PREFIXES and not _PLAIN_NUMBER.fullmatch(value):
        return "'" + value
    return value


def write_csv_atomically(file_name, write):
    """
    Write a CSV file so that a download or an overlapping write of the same file never sees it partly written.

    write fills a temporary file in the same folder, which then replaces file_name in one step. If write fails,
    file_name keeps its previous content and the temporary file is removed.

    :param file_name: The file to write.
    :param write: A function that writes the CSV text to the open file it receives.
    """
    tmp_name = f'{file_name}.{uuid.uuid4().hex}.tmp'
    try:
        with open(tmp_name, 'w', encoding='utf-8', newline='') as file:
            write(file)
        os.replace(tmp_name, file_name)
    finally:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)


def write_dict_as_csv(dic_to_write, file_name, header=True):
    """
    Write dict rows to file_name as CSV, with empty strings for missing values and escaped formulas.

    The file is replaced in one step (see write_csv_atomically).
    Synchronous and CPU-bound for large exports: call it with run_in_threadpool from async code.
    """
    df = pd.DataFrame(dic_to_write)
    df = df.fillna("")
    
    for col in df.columns:
        df[col] = df[col].map(escape_csv_formula)
    write_csv_atomically(file_name, lambda file: df.to_csv(file, index=False, header=header))


@app.get("/admin/projects/{id}/answers/count")
def get_amt_data(request: Request, response: Response, id: int):
    """Return the submitted-answer count for project id."""
    with db_cursor() as cursor:
        cursor.execute("""SELECT count(id) as count FROM "Answers" where "ProjectId"=%s """, (id,))
        result = cursor.fetchone()
        print(result)
        return result


def mask_client_ip(ip):
    """
    Reduce a client IP address to its network before it is stored with an answer.

    :param ip: The address from the X-Real-IP header, IPv4 or IPv6.
    :return: The /24 network of an IPv4 address or the /48 network of an IPv6 address, for example
        '203.0.113.0/24' or '2001:db8:1::/48'; None when ip is not an IP address.
    """
    try:
        address = ipaddress.ip_address(ip.strip())
    except ValueError:
        return None
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    prefix = 24 if address.version == 4 else 48
    return str(ipaddress.ip_network(f"{address}/{prefix}", strict=False))


# Limits of one submitted answer. Real HIT templates submit a few hundred fields at most; the longest value, the
# participants' problem reports, stays well below the value limit. nginx also limits the request to 256 KB.
MAX_ANSWER_FIELDS = 500
MAX_FIELD_NAME_LENGTH = 200
MAX_FIELD_VALUE_LENGTH = 100_000
MAX_ID_LENGTH = 255
REQUIRED_ANSWER_IDS = ("HITId", "WorkerId", "ProjectId")
OPTIONAL_ANSWER_IDS = ("HITTypeId", "AssignmentId")


def check_answer_fields(fields):
    """
    Check the submitted form fields of an answer before they are stored.

    :param fields: The parsed request body: a list of {"name": ..., "value": ...} objects, as jQuery's
        serializeArray makes them.
    :raises HTTPException: 400 when fields is not such a list or a value is not a string, finite number, boolean or
        null, or a name or text value has a character the database cannot store (see is_storable_text); 413 when
        there are more than MAX_ANSWER_FIELDS fields or a name or value is too long.
    """
    if not isinstance(fields, list):
        raise HTTPException(status_code=400, detail="The answer must be a list of form fields.")
    if len(fields) > MAX_ANSWER_FIELDS:
        raise HTTPException(status_code=413, detail=f"An answer can have at most {MAX_ANSWER_FIELDS} fields.")
    for field in fields:
        if not isinstance(field, dict) or not isinstance(field.get("name"), str) or "value" not in field:
            raise HTTPException(status_code=400, detail="Each answer field needs a name and a value.")
        value = field["value"]
        if value is not None and not isinstance(value, (str, int, float, bool)):
            raise HTTPException(status_code=400, detail="An answer value must be text, a number or a boolean.")
        # Python's JSON parser accepts NaN and Infinity and turns 1e309 into infinity; the database rejects them.
        if isinstance(value, float) and not math.isfinite(value):
            raise HTTPException(status_code=400, detail="An answer number must be finite.")
        if len(field["name"]) > MAX_FIELD_NAME_LENGTH:
            raise HTTPException(status_code=413,
                                detail=f"Answer field names can have at most {MAX_FIELD_NAME_LENGTH} characters.")
        if isinstance(value, str) and len(value) > MAX_FIELD_VALUE_LENGTH:
            raise HTTPException(status_code=413,
                                detail=f"Answer values can have at most {MAX_FIELD_VALUE_LENGTH} characters.")
        if not is_storable_text(field["name"]) or (isinstance(value, str) and not is_storable_text(value)):
            raise HTTPException(status_code=400,
                                detail="Answer fields cannot contain NUL characters or unpaired surrogates.")


def is_storable_text(text):
    """
    Tell whether PostgreSQL can store text: it has no NUL character and no unpaired UTF-16 surrogate.

    Python's JSON parser accepts both as \\u0000 and \\ud800 escapes.

    :param text: A string from the parsed request body.
    :return: True when the text can be stored.
    """
    if "\x00" in text:
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def check_answer_ids(key_data, project_id):
    """
    Check the identifiers that tie an answer to its HIT and worker.

    :param key_data: The metadata fields of the answer (see json_formater).
    :param project_id: The project id from the URL.
    :return: HITTypeId, HITId, WorkerId and AssignmentId as text, by name; HITTypeId and AssignmentId are None when
        they are missing.
    :raises HTTPException: 400 when HITId, WorkerId or ProjectId is missing or empty, or ProjectId differs from
        project_id; 413 when an identifier is longer than MAX_ID_LENGTH.
    """
    ids = {}
    for name in REQUIRED_ANSWER_IDS + OPTIONAL_ANSWER_IDS:
        value = key_data.get(name)
        if value is None or isinstance(value, bool):
            ids[name] = None
        else:
            ids[name] = str(value)
        if name in REQUIRED_ANSWER_IDS and (ids[name] is None or not ids[name].strip()):
            raise HTTPException(status_code=400, detail=f"The answer has no {name}.")
        if ids[name] is not None and len(ids[name]) > MAX_ID_LENGTH:
            raise HTTPException(status_code=413, detail=f"{name} can have at most {MAX_ID_LENGTH} characters.")
    if ids.pop("ProjectId").strip() != str(project_id):
        raise HTTPException(status_code=400, detail="The answer belongs to another project.")
    return ids


@app.post("/answers/{project_id}")
async def add_answer(project_id: int, info: Request, x_real_ip: str = Header(None, alias='X-Real-IP')):
    """
    Store a submitted answer; a worker answers a HIT only once.

    The answer must name a HIT of the project in the URL (see check_answer_fields and check_answer_ids for the
    other checks). The first submission gets a freshly generated validation code. NOT EXISTS checks for earlier
    answers, including those excluded from the partial unique index by the migration. ON CONFLICT
    handles concurrent submissions. Both paths reject a repeat with 409 and keep the first answer.

    :param project_id: The project from the URL; the answer is stored under it.
    :param info: Incoming request carrying the answer payload as JSON.
    :param x_real_ip: Client IP forwarded by the proxy; only its network is stored (see mask_client_ip).
    :return: A dict with the worker's validation code under the 'vcode' key.
    """
    try:
        req_info = await info.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="The answer is not valid JSON.") from None
    check_answer_fields(req_info)
    key_data, answers = json_formater(req_info, 'Answer.')
    ids = check_answer_ids(key_data, project_id)
    if x_real_ip is not None:
        masked_ip = mask_client_ip(x_real_ip)
        if masked_ip is not None:
            answers['X-Real-IP'] = masked_ip
    v_code = await run_in_db_thread(store_answer, project_id, ids, answers)
    if v_code is None:
        raise HTTPException(status_code=409, detail="This worker already answered this HIT.")
    return {'vcode': v_code}


def store_answer(cursor, project_id, ids, answers):
    """
    Store an answer to a HIT of project_id unless the worker already answered that HIT (see add_answer).

    :param cursor: A cursor of the transaction (see run_in_db_thread).
    :param project_id: The project from the URL.
    :param ids: The checked identifiers of the answer (see check_answer_ids).
    :param answers: The answer fields; a new validation code is added under 'v_code'.
    :return: The validation code, or None when the worker already answered this HIT.
    :raises HTTPException: 400 when the HIT is not part of the project.
    """
    # FOR SHARE keeps the HIT from being deleted until this answer is stored.
    cursor.execute("""SELECT 1 FROM "Hits" WHERE project_id = %s AND hash_id = %s FOR SHARE""",
                   (project_id, ids["HITId"]))
    if cursor.fetchone() is None:
        raise HTTPException(status_code=400, detail="This task is not part of the project.")
    answers['v_code'] = generate_vcode()
    cursor.execute(
        """WITH incoming (hit_type_id, hit_id, answer, status, worker_id, assignment_id, project_id) AS (
            VALUES (%s, %s, %s::json, %s, %s, %s, %s::integer)
        )
        INSERT INTO "Answers" ("HITTypeId", "HITId", "Answer", "AssignmentStatus", "WorkerId",
                               "AssignmentId", "ProjectId")
        SELECT * FROM incoming
        WHERE NOT EXISTS (
            SELECT 1 FROM "Answers"
            WHERE "ProjectId" = incoming.project_id
              AND "WorkerId" = incoming.worker_id
              AND "HITId" = incoming.hit_id
        )
        ON CONFLICT ("ProjectId", "WorkerId", "HITId") WHERE dedup_exempt = false DO NOTHING
        RETURNING "Answer" ->> 'v_code' AS v_code""",
        (ids["HITTypeId"], ids["HITId"], json.dumps(answers), "Submitted", ids["WorkerId"],
         ids["AssignmentId"], project_id))
    result = cursor.fetchone()
    return None if result is None else result['v_code']


def json_formater(ajax_post, prefix=""):
    """Split serialized form fields into (assignment metadata, prefix-named answer fields)."""
    key_prop = ["hittypeid", "hitid", "assignmentid", "workerid", "url", "campaignid", "projectid"]
    key_remove = ["start_working_time","submission_time"]
    key_without_prefix = ["work_duration_sec"]
    data = {}
    key_data = {}
    for item in ajax_post:
        name = item["name"].lower()
        if name in key_remove: continue
        if name in key_prop:
            key_data[f'{item["name"]}'] = item["value"]
        elif name in key_without_prefix:
            data[f'{item["name"]}'] = item["value"]
        else:
            data[f'{prefix}{item["name"]}'] = item["value"]
    return key_data, data


def generate_vcode():
    """Return a SHA-256 verification code derived from randomized numeric groups."""
    rand = str(random.randint(1000, 9999)) + str(random.randint(1000, 9999)) + str(random.randint(1000, 9999))
    return hashlib.sha256(rand.encode()).hexdigest()


@app.delete("/admin/projects/{id}")
def del_project(id: int, background_tasks: BackgroundTasks):
    """
    Delete project id's HIT/project rows and, once that is committed, its files; background_tasks is unused.

    Respond 409 if the project has answers and 404 if it does not exist. The HIT rows are locked before the answers
    are counted: an answer that is being stored holds FOR SHARE on its HIT (see store_answer), so the count waits
    for it, and a later answer waits until the HITs are deleted and is then rejected. A failed deletion keeps the
    files.
    """
    with db_cursor() as cursor:
        cursor.execute("""SELECT hash_id FROM "Hits" WHERE project_id = %s FOR UPDATE""", (id,))
        hits = cursor.fetchall()
        # check if the project has answers
        cursor.execute("""SELECT count(id) as count FROM "Answers" where "ProjectId"=%s """, (id,))
        result = cursor.fetchone()
        print(result)
        if result['count'] > 0:
           ans = result['count']
           print(f"Project {id} has {ans} answers, cannot delete it")
           raise HTTPException(status_code=409, detail=f"Project {id} has {ans} answers, cannot delete it")
        print(id)
        cursor.execute("""SELECT * FROM "Projects" where id =%s """, (str(id), ))
        project = cursor.fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail=f"Project {id} not found")
        html = project["data_for_amt"]["html"]
        csv_file = project["data_for_amt"]["csv"]
        project_files = [html, csv_file, html.replace("downloads/AMT_", "projects/"),
                         csv_file.replace("downloads/data_", "projects/")]
        print(hits)
        cursor.execute(""" DELETE FROM "Hits" WHERE  project_id= %s""", (id,))
        # delete project
        cursor.execute(""" DELETE FROM "Projects" WHERE  id= %s""", (id,))
    for file_name in project_files:
        delete_file(file_name)

def delete_file(filename):
    """Remove a local file or the local path of a server-made URL or /api/... link, printing deletion errors."""
    if filename[:4] == "http":
        filename = "/".join(filename.split("/")[3:])
    filename = filename.lstrip("/")
    print(f"delete_file: {filename}")
    try:
        os.remove(f'./{filename}')
    except Exception as e:
        print(e)
