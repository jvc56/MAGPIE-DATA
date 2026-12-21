# Data releases

MAGPIE gets its data from this repository's GitHub releases, tagged
`data-YYYYMMDD`. Each holds:

| Asset | Used by |
|---|---|
| `manifest.json` | everything: the tag, the tarball's and every file's size and SHA-256, and each lexicon's files, distribution, whether it is current, its definitions and its opening book |
| `data-YYYYMMDD.tgz` | `magpie data fetch`, MAGPIE's `download_data.sh` and CI |
| each data file, its path with `/` replaced by `__` (`lexica__CSW24.kwg`); files with the same contents share the asset of the first of them by path, which their `source` in the manifest names | MAGPIEdx, which downloads a lexicon's files one by one, and the web build |

MAGPIE reads the latest release's manifest from
`https://github.com/jvc56/MAGPIE-DATA/releases/latest/download/manifest.json`,
so a new edition of a lexicon reaches users with no new MAGPIE:
`magpie data fetch` gets the new tarball, and MAGPIEdx lists the new
edition and offers an update for files that changed. MAGPIE's development
and CI stay on the release named in its `data-release.txt`.

Releases are immutable once published: a fix is a new tag, such as
`data-20270115-2`. Opening books have their own releases,
`book-<LEXICON>-<date>`, created with `gh release create --latest=false`
so they are never the latest release, which would hide the data's
manifest.

Definitions (`defs/`) stay out of releases: MAGPIEdx downloads them from
main.

A lexicon with belief networks (`lexica/<LEXICON>.belief` and
`.beliefobs`, for MAGPIE's `-ibelief`) has them and their license in its
files; see `belief/README.md` for where they come from.

## Publishing a new edition

1. Add its files under `data/` (`lexica/CSW27.kwg`, `.klv2`, and its
   tables in `strategy/`), and its line in `lexica.json`, with
   `"current": false` on the edition it replaces. The order of
   `lexica.json` is the order MAGPIEdx lists the current editions in.
   Merge.
2. Run Actions ▸ Release data ▸ Run workflow on main, with the tag
   `data-YYYYMMDD`.
3. If it has an opening book, publish it as `book-CSW27-<date>` with
   `--latest=false`, and give its line in `lexica.json` a `book`:
   ```json
   "book": {"tag": "book-CSW27-<date>", "source": "CSW27.obk.gz",
            "gzSha256": "…", "gzBytes": 0, "sha256": "…", "bytes": 0}
   ```
   (the `.obk.gz`'s SHA-256 and size, then the unpacked `.obk`'s). The
   book reaches users with the next data release.
4. Deploy MAGPIE's web build by hand (Actions ▸ Deploy web in MAGPIE).

`python3 release/make_release.py --tag data-YYYYMMDD --out DIR` stages a
release locally, as the workflow does, to look at before publishing. The
release is built from the newest `data/versioned/<version>/`, as the
versioned tarballs are.

`versioned-tarballs/` holds the tarballs MAGPIE released before
releases existed, which those MAGPIEs still download.
