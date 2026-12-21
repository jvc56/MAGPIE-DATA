# Belief networks

`data/lexica/<LEXICON>.belief` and `.beliefobs` are ZeroBerry's opponent rack
belief network and the observer network it reads, which MAGPIE's `-ibelief`
uses to guess the tiles the opponent kept after their move. They are
[ZeroBerry](https://github.com/int3/zeroberry)'s trained weights (MIT,
Jez Ng; `data/lexica/zeroberry-LICENSE.txt`, which the release lists with
them), converted to the flat format MAGPIE's C port reads.

Only NWL23 has them. They come from ZeroBerry's
[v1.0 release](https://huggingface.co/int3/zeroberry):

| File | From | Checkpoint SHA-256 | File SHA-256 |
|---|---|---|---|
| `NWL23.belief` | `zeroberry-belief-3.8m.pt` | `e92d2bec…7effd3` | `1813a451…62c68` |
| `NWL23.beliefobs` | `zeroberry-belief-observer-q-1.8m.pt` | `c919e64b…339f60` | `0670bf61…636a4` |

To make them again (PyTorch and NumPy):

```
python3 belief/export_belief.py zeroberry-belief-3.8m.pt data/lexica/NWL23.belief
python3 belief/export_observer.py zeroberry-belief-observer-q-1.8m.pt data/lexica/NWL23.beliefobs
```

The format: `ZBNW`, then little-endian u32 version (1) and tensor count,
then for each tensor its name's length and bytes, its number of dimensions
and each dimension, and its float32 values. The model's settings are
one-value tensors named `cfg.<key>`.
