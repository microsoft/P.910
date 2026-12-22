# Configuration

The HTML pages of the server are kept as `*.template` files with placeholders such as `<<JQUERY_JS>>`. The configure step
writes the final `.html` files next to them and replaces each placeholder with the value in `configs/online.yaml`. The values
point to the local copies of jQuery and Bootstrap that `../download_assets.sh` downloads, so the pages load no script from
another site.

Run it once after cloning, and again after changing a template or `configs/online.yaml`. The generated `.html` files are not
part of the repository.

## Ubuntu

This is the step used in [Set up a new server](../README.md#set-up-a-new-server):

```bash
bash setup_ubuntu.sh
```

It runs `install_dependencies.sh` (installs `yq` and `jq` with `apt-get`), then `./configure.sh -c configs/online.yaml`.
The `yq` package exists from Ubuntu 24.04 on; on older releases use the Python version below.

## Other systems

Use the Python version. `configure.sh` needs the Python-based `yq` (the `yq` package of Ubuntu and Debian) and GNU `sed`,
so it does not work on macOS or with other `yq` implementations.

```bash
pip install pyyaml requests
python configure.py -c configs/online.yaml
```

## Configuration file

Each entry under `convert` describes one file:

| Key | Meaning |
|---|---|
| `location` | Template file, relative to `common.base_path` (the `hitapp_server` folder). |
| `write_to` | Optional output file. Without it, a file ending in `.template` is written without that ending. |
| `is_template` | `true` when `location` is a `.template` file. |
| `substitutions` | Placeholder names and their values. `JQUERY_JS: ../assets/jquery.min.js` replaces `<<JQUERY_JS>>`. |

Each entry under `download` describes one file to download; `configure.sh` and `configure.py` read the same keys:

| Key | Meaning |
|---|---|
| `location` | URL of the file. |
| `write_to` | List of paths, relative to `common.base_path`, that the file is written to. |
