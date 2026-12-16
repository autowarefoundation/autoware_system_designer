# Design format schemas

One folder per design format version, one JSON Schema file per entity type (`node`, `module`, `system`, `parameter_set`).
A design file is validated against the schema of the version it declares, resolved by `json_schema_loader.resolve_schema_version`:

- the file of the declared version, if it exists;
- else the closest older version (the largest version below the declared one);
- else the oldest version available (a design older than every schema).

## Adding a format version

- A version is incremented only by a format change:
  a change of a root key of an entity type is a minor version, a change below a root key is a patch version.
- A version folder holds only the entity types that change in that version.
- A released schema file is never modified.
- A new schema file is a patch over the previous version of the same entity type:

  ```json
  {
    "$base": "0.4.0",
    "title": "System Entity Schema 0.5.0",
    "properties": {
      "compute_units": { "type": "array" },
      "components": { "items": { "properties": { "arguments": null } } }
    }
  }
  ```

  The keys beside `$base` are a JSON Merge Patch ([RFC 7386](https://www.rfc-editor.org/rfc/rfc7386)) applied to the base schema:
  objects merge key by key, any other value (arrays included) replaces the base value, and `null` removes the key.
  A base may be a patch itself; the loader applies the chain.

- `load_schema(entity_type, version)` returns the complete schema; `test/test_json_schema_loader.py` checks that every file composes to a valid schema.
