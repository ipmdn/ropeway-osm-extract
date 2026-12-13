# Data license

The OpenStreetMap data used to build the `.rtox.gz` extracts published by this repository (and the
small sample committed in `test-extract/`) is © OpenStreetMap contributors, available under the
**Open Database License (ODbL) 1.0**.

Full license text: <https://opendatacommons.org/licenses/odbl/1.0/>
Summary: <https://opendatacommons.org/licenses/odbl/summary/>
OpenStreetMap's own copyright and license page: <https://www.openstreetmap.org/copyright>

## What this means for a derived extract

A `.rtox.gz` file produced by this generator is a **derivative database** under ODbL: it contains
OpenStreetMap data, reshaped into a different (binary) format. Anyone who redistributes such an
extract — including this repository's own monthly release — must:

- keep the attribution notice (`© OpenStreetMap contributors, ODbL 1.0`), which this generator
  already writes into every `.rtox` file's own header as well as in this repository's README;
- make the derived database (or the means to produce it) available under ODbL to anyone it is
  shared with — this repository, and its generator, exist specifically to satisfy that requirement:
  the generator is public, and every published extract is a public GitHub release.

This note is a practical summary, not legal advice. The ODbL texts linked above are the actual
license.
