# Wordle Lab · sources and credits

Wordle Lab is a personal project by Sulaiman Shaikh, developed with AI assistance. It is independent of The New York Times. Wordle and WordleBot are names used here to identify the products being studied. This project uses its own interface and scoring rules.

The MIT license covers original code and documentation. Third-party data, names, and dependencies retain their respective rights and licenses. The MIT grant does not relicense the source dictionaries or puzzle records. Check the original sources and applicable terms before reusing those datasets.

- The accepted vocabulary and legacy candidate sequence were extracted from [the public game client](https://wordle.rd.nyt.net/). See [source metadata](data/source.json) for the specific URL, counts and digests.
- The archive stores dates, numeric IDs, solutions and source URLs from the [dated puzzle endpoint](https://www.nytimes.com/svc/wordle/v2/2021-06-19.json). It contains spoilers for past games.
- The strategy tables and ranking export are computations on the pinned dictionaries. For background on exact Wordle optimization see [Bertsimas and Paskov](https://pubsonline.informs.org/doi/10.1287/opre.2022.0434).
- Colors draw on [Catppuccin Mocha](https://catppuccin.com/palette/). The browser UI uses [Lucide](https://lucide.dev/license). The native app uses Qt for Python (PySide6). See the dependency manifests and upstream projects for licensing.
