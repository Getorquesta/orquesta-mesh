# {{name}}

An agent mesh made with [orquesta-mesh](https://github.com/Getorquesta/orquesta-mesh).

```
mesh.jsonc          who may ask whom
agents/*.jsonc      one file per agent: engine, folder, what it offers
```

Run a request on this machine, no server:

```bash
orquesta-mesh kickoff --from architect --to builder --encargo --share-diff \
  "Implement the parser sketched in src/parse.py and add tests"
```

Across machines, start a hub and one worker per agent:

```bash
orquesta-mesh hub                 # terminal 1
orquesta-mesh plan && orquesta-mesh apply
orquesta-mesh serve builder       # on the builder's machine
orquesta-mesh ask builder --as architect --encargo --share-diff "…"
```
