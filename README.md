# epub-to-amz3

Turn an EPUB into an AZW3 for sideloading onto a Kindle.

## Dependencies

### Calibre

Calibre is free software, licensed under GPL-3.0. The app uses its `ebook-convert` command.

On Ubuntu 24.04:

```bash
sudo apt install calibre
```

That installs Calibre 7.6.0 from Ubuntu's universe repository. Confirm the command is on your PATH:

```bash
ebook-convert --version
```

### Python

The app runs on Python 3.12 as shipped with Ubuntu. No extra Python packages are required.

`python3` on your PATH may be some other install. Use Ubuntu's interpreter:

```bash
/usr/bin/python3 --version
```

That reports Python 3.12.x.

## Run

From this directory:

```bash
/usr/bin/python3 -m epub_to_amz3
```

The command prints a `http://127.0.0.1:<port>` address and opens it in your browser. Stopping the command stops the page.
