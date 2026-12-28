#!/usr/bin/env python3
"""Stage a data release: everything the release workflow uploads.

    python3 release/make_release.py --tag data-20270115 --out DIR

writes into DIR:

  data-<date>.tgz   the data tarball, as data/update_versioned_data.sh
                    builds it from the newest data/versioned/<version>/
                    (links followed, but a link to a file in its own
                    directory kept as a link), with fixed times and owners,
                    so the same data gives the same tarball
  assets/           each file of that data as its own asset, its path with
                    "/" replaced by "__" (lexica__CSW24.kwg); links are
                    copies of what they name. Files with the same contents
                    share one asset, the first of them by path: the others'
                    sources name it, so each is uploaded and downloaded once
  manifest.json     what MAGPIE reads (format 1): the tag, where the assets
                    are, the tarball's and each file's size and SHA-256, and
                    for each lexicon in lexica.json its files, distribution,
                    whether it is current, its definitions and its book
  notes.md          the release's notes

The manifest lists what MAGPIEdx downloads for a lexicon: its word graph,
its leaves, its rack value table when it has one (the exact pool shift's),
its belief networks and their license when it has them (-ibelief), and its
optional tables; its letter distribution and win percentages; and the board
layout every game needs. Every lexicon with a word graph and
leaves must have its line in lexica.json, and every line there its files,
or nothing is written.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
REPOSITORY = "jvc56/MAGPIE-DATA"
FORMAT = 1
TAG_PATTERN = re.compile(r"^data-\d{8}(-\d+)?$")
COMMON = ["layouts/standard15.txt"]
# ZeroBerry's belief networks, which guess the tiles the opponent kept
# (MAGPIE's -ibelief): both or neither, and their license with them.
BELIEF_NETWORKS = ["{lexicon}.belief", "{lexicon}.beliefobs"]
BELIEF_LICENSE = "lexica/zeroberry-LICENSE.txt"
OPTIONAL_TABLES = ["{lexicon}.pat", "{lexicon}_inftemp.csv", "{lexicon}_pegadjust.csv"]
# Folders of a data version that are data; the rest of data/ is tools.
DATA_FOLDERS = ["layouts", "letterdistributions", "lexica", "strategy"]

# The engine's lexicon-name prefixes and their letter distributions
# (ld_get_default_name_from_lexicon_name in MAGPIE's
# src/ent/letter_distribution.h). A new prefix needs a new MAGPIE.
DISTRIBUTION_PREFIXES = [
    ("english", ["CSW", "NWL", "OSPD", "OSW", "SOWPODS", "TWL", "WOW", "America", "CEL"]),
    ("german", ["RD"]),
    ("norwegian", ["NSF"]),
    ("catalan", ["DISC"]),
    ("french", ["FRA"]),
    ("polish", ["OSPS"]),
    ("dutch", ["DSW"]),
]


def distribution_of(lexicon):
    for distribution, prefixes in DISTRIBUTION_PREFIXES:
        if any(lexicon.startswith(prefix) for prefix in prefixes):
            return distribution
    return None


def newest_version():
    versions = sorted(path for path in (DATA / "versioned").iterdir() if path.is_dir())
    if not versions:
        raise SystemExit("data/versioned has no data version")
    return versions[-1]


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def kept_links(version):
    """{data path: target} for each link to a file in its own directory, which
    the tarball keeps as a link, as data/update_versioned_data.sh does."""
    links = {}
    for folder in DATA_FOLDERS:
        for path in sorted((DATA / folder).rglob("*")):
            if path.is_symlink() and "/" not in os.readlink(path):
                relative = path.relative_to(DATA).as_posix()
                if (version / relative).exists():
                    links[relative] = os.readlink(path)
    return links


def data_files(version):
    """{data path: the file it holds}, following every link, for the data
    version's folders."""
    files = {}
    for folder in DATA_FOLDERS:
        top = version / folder
        if not top.exists():
            continue
        for path in sorted(top.resolve().rglob("*")):
            if path.is_file():
                relative = f"{folder}/{path.relative_to(top.resolve()).as_posix()}"
                files[relative] = path.resolve()
    return files


def tar_info(name, kind, size=0, link=""):
    info = tarfile.TarInfo(name)
    info.type = kind
    info.size = size
    info.linkname = link
    info.mtime = 0
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.mode = 0o755 if kind == tarfile.DIRTYPE else (0o777 if kind == tarfile.SYMTYPE else 0o644)
    return info


def write_tarball(files, links, destination):
    """A ustar tarball of `files` under data/, in name order, with nothing in
    it that varies from one build to the next."""
    directories = {"data"}
    for path in list(files) + list(links):
        parts = path.split("/")[:-1]
        for count in range(1, len(parts) + 1):
            directories.add("data/" + "/".join(parts[:count]))
    entries = sorted(directories | {f"data/{path}" for path in files})
    with open(destination, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as tar:
                for name in entries:
                    path = name[len("data/"):]
                    if name in directories:
                        tar.addfile(tar_info(name, tarfile.DIRTYPE))
                    elif path in links:
                        tar.addfile(tar_info(name, tarfile.SYMTYPE, link=links[path]))
                    else:
                        with open(files[path], "rb") as stream:
                            size = os.fstat(stream.fileno()).st_size
                            tar.addfile(tar_info(name, tarfile.REGTYPE, size), stream)


def asset_name(path):
    return path.replace("/", "__")


def describe(path, files, described):
    """The manifest's entry for data path `path`, or None when there is none."""
    if path not in files:
        return None
    return described[path]


def lexicon_entry(line, files, described, distributions):
    name = line["name"]
    distribution = distribution_of(name)
    if distribution is None:
        raise SystemExit(f"lexica.json: {name} has no known letter distribution")
    entries = [describe(f"lexica/{name}.kwg", files, described),
               describe(f"lexica/{name}.klv2", files, described)]
    if None in entries:
        raise SystemExit(f"lexica.json: {name} needs lexica/{name}.kwg and .klv2")
    # Keep a lexicon's attribution with its graph on per-file downloads.
    notice = describe(f"lexica/{name}-LICENSE.txt", files, described)
    if notice:
        entries.append(notice)
    # The leaves' rack value table, for the exact pool shift (-poolshift
    # exact); without it MAGPIE shifts the leaves linearly.
    rack_values = describe(f"lexica/{name}.rvt", files, described)
    if rack_values:
        entries.append(rack_values)
    networks = [describe(f"lexica/{network.format(lexicon=name)}", files, described)
                for network in BELIEF_NETWORKS]
    if any(networks):
        if None in networks:
            raise SystemExit(f"{name} needs both lexica/{name}.belief and .beliefobs")
        license_entry = describe(BELIEF_LICENSE, files, described)
        if license_entry is None:
            raise SystemExit(f"{name}'s belief networks need {BELIEF_LICENSE}")
        entries.extend(networks + [license_entry])
    for table in OPTIONAL_TABLES:
        entry = describe(f"strategy/{table.format(lexicon=name)}", files, described)
        if entry:
            entries.append(entry)
    if distribution not in distributions:
        distribution_files = [describe(f"letterdistributions/{distribution}.csv", files, described),
                              describe(f"strategy/winpct_{distribution}.csv", files, described)]
        distributions[distribution] = [entry for entry in distribution_files if entry]
    entry = {"name": name, "distribution": distribution, "current": bool(line.get("current"))}
    definitions = line.get("definitions")
    if definitions:
        if not (ROOT / "defs" / f"{definitions}.tsv").is_file():
            raise SystemExit(f"lexica.json: {name}'s definitions, defs/{definitions}.tsv, aren't there")
        entry["definitions"] = definitions
    entry["files"] = entries
    book = line.get("book")
    if book:
        keys = ["tag", "source", "gzSha256", "gzBytes", "sha256", "bytes"]
        missing = [key for key in keys if key not in book]
        if missing:
            raise SystemExit(f"lexica.json: {name}'s book needs {', '.join(missing)}")
        entry["book"] = {key: book[key] for key in keys}
    return entry


def check_lexica(lines, files):
    names = [line["name"] for line in lines]
    duplicated = sorted({name for name in names if names.count(name) > 1})
    if duplicated:
        raise SystemExit(f"lexica.json lists {', '.join(duplicated)} more than once")
    on_disk = sorted(
        path[len("lexica/"):-len(".kwg")]
        for path in files
        if path.startswith("lexica/") and path.endswith(".kwg")
        and "_" not in path and f"{path[:-len('.kwg')]}.klv2" in files
        and distribution_of(path[len("lexica/"):-len(".kwg")])
    )
    unlisted = [name for name in on_disk if name not in names]
    if unlisted:
        raise SystemExit(f"lexica.json has no line for {', '.join(unlisted)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tag", required=True, help="data-YYYYMMDD, or data-YYYYMMDD-2 and on")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--base-url", help="where the assets are (default: the tag's release)")
    args = parser.parse_args()
    if not TAG_PATTERN.match(args.tag):
        raise SystemExit(f"{args.tag} isn't data-YYYYMMDD or data-YYYYMMDD-N")
    base_url = args.base_url or f"https://github.com/{REPOSITORY}/releases/download/{args.tag}"
    lines = json.loads((ROOT / "lexica.json").read_text())["lexica"]
    version = newest_version()
    files = data_files(version)
    check_lexica(lines, files)
    links = kept_links(version)

    out = args.out.resolve()
    if out.exists():
        shutil.rmtree(out)
    assets = out / "assets"
    assets.mkdir(parents=True)
    described = {}
    # The asset holding each contents, by SHA-256.
    asset_of = {}
    for path, source in sorted(files.items()):
        digest = sha256_of(source)
        if digest not in asset_of:
            asset_of[digest] = asset_name(path)
            shutil.copyfile(source, assets / asset_of[digest])
        described[path] = {"path": path, "source": asset_of[digest],
                           "sha256": digest, "bytes": source.stat().st_size}
    shared = len(files) - len(asset_of)
    print(f"{len(files)} files from data/versioned/{version.name}, "
          f"{sum(entry['bytes'] for entry in described.values()) / 1e6:.0f} MB, "
          f"in {len(asset_of)} assets ({shared} files share another's)")

    tarball = out / f"{args.tag}.tgz"
    write_tarball(files, links, tarball)
    print(f"{tarball.name}: {tarball.stat().st_size / 1e6:.0f} MB")

    distributions = {}
    lexica = [lexicon_entry(line, files, described, distributions) for line in lines]
    common = [describe(path, files, described) for path in COMMON]
    if None in common:
        raise SystemExit(f"the data has no {', '.join(COMMON)}")
    manifest = {
        "format": FORMAT,
        "tag": args.tag,
        "baseUrl": base_url,
        "tarball": {"source": tarball.name, "sha256": sha256_of(tarball),
                    "bytes": tarball.stat().st_size},
        "common": common,
        "distributions": distributions,
        "lexica": lexica,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")

    current = [entry["name"] for entry in lexica if entry["current"]]
    older = [entry["name"] for entry in lexica if not entry["current"]]
    books = [f"{entry['name']} ({entry['book']['tag']})" for entry in lexica if "book" in entry]
    notes = [
        f"MAGPIE's data, from data/versioned/{version.name}.",
        "",
        f"- Current lexica: {', '.join(current)}",
        f"- Older lexica: {', '.join(older)}",
        f"- Opening books: {', '.join(books) or 'none'}",
        "",
        f"`magpie data fetch` downloads {tarball.name}; MAGPIEdx downloads a lexicon's "
        "files one by one. manifest.json lists them all with their SHA-256s.",
    ]
    (out / "notes.md").write_text("\n".join(notes) + "\n")
    print(f"wrote {out}: {len(lexica)} lexica, {len(current)} current")


if __name__ == "__main__":
    main()
