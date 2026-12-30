# FixMyEPUB

Cleans up EPUB books in two ways:

- **Credit pages:** removes the pages added by third-party taggers (`intro.xhtml` and `nav.xhtml`), along with every link to them.
- **Direction:** corrects books whose text or page turning runs the wrong way, such as Hebrew or Arabic books set left to right.

Use it as a **calibre plugin**, which fixes books as you add them to your library, or as a **[web app](https://fixmyepub.web.app/)**, which fixes a batch of files in your browser.

It was previously called EPUB Fixer, and before that EPUB Credit Cleaner.

## What it does

**Credit pages**

- On by default. Works on books that have an `intro.xhtml`. Other books keep their `nav.xhtml`, which is usually their real table of contents.
- Keeps the chapter menu working. When `nav.xhtml` is removed, its chapter list is kept in a hidden `toc.xhtml`, without the credit link.
- Watches for an `intro.xhtml` of more than 600 characters, because that may be the book's own introduction. The plugin leaves it in place and lists the book for you to check. The web app removes it and shows a warning.

**Direction** (on by default)

- Decides each book's direction from its text, not its language tag.
- Retags Hebrew books that are marked as another language, such as `en-US`, to `he`. Other mismatches, such as Arabic or Yiddish text tagged as English, are not changed; the web app mentions them in its report.
- Corrects the page-turning direction, the text direction, and text aligned to the wrong side. Paragraphs in the other language keep their own direction.
- Leaves unclear books alone and lists them for you to check: mixed languages, very little text, manga, and Hebrew stored backwards. In the web app you can choose the direction for most of these yourself.
- Doesn't mirror indents and margins. In fixed-layout books only the page turning and language tag are corrected.
- EPUB 2 has no official page-turning setting. Many readers use it anyway, but a strict validator may complain.

## calibre plugin

1. If you have **EPUB Fixer** or **EPUB Credit Cleaner**, remove it first in **Preferences → Plugins**. Your EPUB Fixer settings carry over.
2. Download [`FixMyEPUB.zip`](FixMyEPUB.zip) from this repo. Don't unzip it, and don't use GitHub's **Code → Download ZIP**, which packs the files differently.
3. In calibre, open **Preferences → Plugins → Load plugin from file** and choose the ZIP.
4. Restart calibre.

Needs calibre 5 or later. Version 2.3.0 was tested on calibre 7.6 for Linux.

- Runs on every EPUB you add. Books already in your library are not touched.
- Changes only the copy in your library, never the file you added.
- Never blocks an import: damaged or copy-protected books are added unchanged.

For the settings and a report of what was fixed, open **Preferences → Plugins**, search for "FixMyEPUB" and click **Customize plugin**.

## Web app

**[Open the web app](https://fixmyepub.web.app/)**

- Add files or a whole folder. Fixed copies are saved with the same filenames, along with a report. Each book is checked as soon as you add it, and nothing is saved until you choose **Fix and download** or **Download as ZIP**. If a suggested fix is wrong for a book, cross it out with the **×** next to it.
- Everything runs on your computer. Your books are not uploaded.
- **Fix and download** saves each fixed book as a normal download, one after the other. The first time, your browser may ask to allow multiple downloads. You can also download them all as one ZIP.
- Options: **Autofix direction** (on), **Remove credit pages and nav** (on), **Also save the books that needed no fixing** (off).

### Install it as an app

- **Windows, in Chrome or Edge:** open the web app and click the install icon in the address bar. You can then right-click an `.epub` file and choose **Open with → FixMyEPUB**.
- **iPhone:** in Safari, tap **Share → Add to Home Screen**. On a phone, **Download as ZIP** is the safest way to save several books.

It works offline after the first visit and updates itself when you are online.

It is one self-contained file, [`webapp/index.html`](webapp/index.html), so you can also download it and use it offline. The other files in that folder are only for installing it from the website.

## Publish the web app

The web app is the `webapp` folder. Pushing a change to it on `main` publishes it to Firebase Hosting ([workflow](.github/workflows/deploy-web-app.yml)). To publish by hand instead, run this in the repository folder:

```
npx -y firebase-tools deploy --only hosting --project fixmyepub
```

## Build the plugin

The plugin is the single file `__init__.py`. After editing it, put it at the top level of a new ZIP:

```powershell
Compress-Archive -Force -Path __init__.py -DestinationPath FixMyEPUB.zip
```
