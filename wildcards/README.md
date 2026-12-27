# Wildcard lists

Starter wildcard lists for the **Wildcards** node (`Honda_Wildcards`).
Point the node's *Wildcards Folder* at a folder containing `.txt` list
files (one entry per line; `#` lines are comments) and reference them in
the template as `__name__` (subfolders as `__sub/name__`).

## mono-pictogram/

English subject lists for mono-pictogram icon generation:
`animals`, `jobs`, `objects`, `actions`. Example template:

```
subject: {__jobs__ __actions__|__animals__|__objects__}, one solid black pictogram figure seen from the front, symmetrical composition, large clearly readable shapes, a few large white negative-space details, only the main subject
```

with a fixed style block in the node's *Suffix* field. Copy the lists and
extend them freely — diversity comes from list size and combinations.
