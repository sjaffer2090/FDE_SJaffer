# Databricks: Unity Catalog and Genie

1. Load the four tables into `coldchain.core`.
2. Run `semantic_layer.sql`. It creates one metric view per fact table, generated from `semantic/model.yaml`.
3. Run `governance.sql`. It adds tags, a column mask and a row filter.
4. Create a Genie space with only `shipments_metrics` and `readings_metrics`. Leaving out the raw tables keeps Genie on the agreed definitions.
5. Add this instruction to the space: "Spoilage rate and excursion rate are different measures. If the question is unclear, ask which one is meant."
6. Call the space from Python with `GenieSpace` in `adapters/databricks.py`.

Genie runs SQL as the calling identity. Use on-behalf-of-user sign-in so that each person's Unity Catalog policies apply. A shared service principal would give every user the same view.

**Status:** the client is tested against the Databricks SDK's own types. The SQL is checked for structure and has not been run on a live workspace.
