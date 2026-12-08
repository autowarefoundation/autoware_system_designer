# Design format schemas

One folder per design format version, one JSON Schema file per entity type (`node`, `module`, `system`, `parameter_set`).
A design file is validated against the schema of the version it declares, resolved by `json_schema_loader.resolve_schema_version`:

- the file of the declared version, if it exists;
- else the largest patch version of the same minor;
- else the closest larger minor, else the largest version available (a design newer than this tool).

## Adding a format version

- A version folder holds only the entity types that change in that version.
- A released schema file is never modified.
- A new schema file is a patch over the previous version of the same entity type:

  ```json
  {
    "$base": "0.4.0",
    "title": "System Entity Schema 0.5.0",
    "properties": {
      "compute_units": { "type": "array" },
      "remaps": null
    }
  }
  ```

  The keys beside `$base` are a JSON Merge Patch ([RFC 7386](https://www.rfc-editor.org/rfc/rfc7386)) applied to the base schema:
  objects merge key by key, any other value (arrays included) replaces the base value, and `null` removes the key.
  A base may be a patch itself; the loader applies the chain.

- `load_schema(entity_type, version)` returns the complete schema; `test/test_json_schema_loader.py` checks that every file composes to a valid schema.
