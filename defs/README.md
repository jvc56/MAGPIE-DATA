# Definitions

One TSV a lexicon, `<LEXICON>.tsv`, with a line for each word in the
lexicon, in alphabetical order:

```
<WORD><lexical symbols><tab><definition>
```

The word is always in capitals, and any lexical symbols follow it
directly: `#`, `$`, `+` and `x`, as the lexicon's own lists mark words.
Since `x` is lower case, the word is the leading run of capitals.

| File | Lexicon | Words |
|---|---|---|
| CSW24.tsv | Collins Scrabble Words 2024 | 280,887 |
| NWL23.tsv | NASPA Word List 2023 | 196,601 |
| WOW24.tsv | WGPO Official Words 2024 | 195,383 |

Each file's words are exactly its lexicon's (`data/lexica/<LEXICON>.kwg`).
