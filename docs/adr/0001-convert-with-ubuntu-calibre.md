# Convert with Ubuntu's Calibre package

The app turns an EPUB into an AZW3 on the same machine. Conversion is Calibre's `ebook-convert`, installed with `sudo apt install calibre` on Ubuntu 24.04 (Calibre 7.6.0). Calibre is free (GPL-3.0), already in Ubuntu's repositories, and it carries title, author, cover, and table of contents into the AZW3.

## Considered Options

- **Our own AZW3 packager.** AZW3 is a packaged ebook with its own markup and metadata. Matching covers, the table of contents, and the range of EPUBs people actually have would mean rebuilding what Calibre already converts.
- **Calibre's upstream binary installer.** Current upstream is 9.20.0, installed by running their shell script as root. Ubuntu's package is older, and it is the one-command install.

## Consequences

- Setup tells you to install the Ubuntu package, and the app expects `ebook-convert` on `PATH`.
- Conversion behavior is Calibre 7.6.0's. Features added in later Calibre releases are outside this choice.
- The convert call uses Calibre's generic Kindle output profile (`--output-profile kindle`), aimed at an e-ink Kindle.
