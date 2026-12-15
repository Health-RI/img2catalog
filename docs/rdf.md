# RDF

The `rdf` output writes the mapped metadata as RDF. It comes after the mapping. Use it to check your source and
configuration before you push to a [FAIR Data Point](fdp.md).

```sh
img2catalog xnat --server https://xnat.health-ri.nl map-xnat-hriv2 rdf
```

## Options

| Option | Description |
|---|---|
| `-o`, `--output` | File to write to. Without it, the RDF is printed to the terminal |
| `-f`, `--format` | `turtle` (default), `xml`, `n3`, `nt`, `pretty-xml`, `trix`, `trig`, `nquads`, `json-ld` or `hext` |

For example, to write JSON-LD to a file:

```sh
img2catalog xnat --server https://xnat.health-ri.nl map-xnat-hriv2 rdf -o catalog.jsonld -f json-ld
```
