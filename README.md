# EPUB Credit Cleaner

A calibre plugin that automatically removes credit pages added by third-party taggers from EPUB books as you add them to your library.

It looks for two files inside each EPUB, `intro.xhtml` and `nav.xhtml`, and removes them along with every link to them.

## Install

1. Download [`EPUB Credit Cleaner.zip`](EPUB%20Credit%20Cleaner.zip) from this repo. Don't unzip it, and don't use GitHub's **Code → Download ZIP**, which packs the files differently.
2. In calibre, open **Preferences → Plugins → Load plugin from file** and choose the ZIP.
3. Restart calibre.

Needs calibre 5 or later. Tested on calibre 9.19 for Windows.

## What it does

- Runs on every EPUB you add. Books already in your library are not touched.
- Changes only the copy in your library, never the file you added.
- Skips books that have no `intro.xhtml` (default). In most books `nav.xhtml` is just the normal table of contents.
- Keeps the chapter menu working. When `nav.xhtml` is removed, its chapter list is kept in a hidden `toc.xhtml`, without the credit link.
- Leaves a book alone, and lists it for you to check, if its `intro.xhtml` has more than 600 characters, because that may be the book's own introduction.
- Never blocks an import: damaged or copy-protected books are added unchanged.

## Report and settings

Open **Preferences → Plugins**, search for "EPUB Credit Cleaner" and click **Customize plugin**. You'll see how many books were cleaned, which ones, and what was removed from each. The "Skip books that have no intro.xhtml" setting is there too.

## Web version

Clean a batch of EPUBs in your browser, without calibre: **[open the web app](https://asafco83.github.io/Calibre-plugin_EPUB-credit-cleaner/webapp/)**

- Add files or a whole folder. Clean copies are saved with the same filenames, along with a report of what was cleaned.
- Everything runs on your computer. Your books are not uploaded.
- Use Chrome or Edge to save straight to a folder. Other browsers can download a ZIP.
- Like the plugin, it skips books that have no `intro.xhtml` by default. Untick that option to also process books that only have `nav.xhtml`.

It is one self-contained file, [`webapp/index.html`](webapp/index.html), so you can also download it and use it offline.

## Build

The plugin is the single file `__init__.py`. After editing it, put it at the top level of a new ZIP:

```powershell
Compress-Archive -Force -Path __init__.py -DestinationPath "EPUB Credit Cleaner.zip"
```
