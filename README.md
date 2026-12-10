# Autoglass Photo Sorter

Desktop app for Alpine Glass. It sorts job photos into vehicle folders, checks
ICBC claim paperwork against those photos, and files each finished claim. The
shop password protects the whole app.

## Layout

```
source/
  src/                 the app (the launcher runs it as "python -m app")
    app.py             main window: import, review and export photos
    interface.py       shared look: themes, buttons, progress, help
    photo_lists.py     photo and job lists (drag and drop)
    job_dialogs.py     start-job and move-to-job dialogs
    review.py          which photos belong to which job
    recognition.py     reads plates and VIN labels from photos (OCR)
    workflow.py        scan a card, verified export, clear card

    claim_window.py    Claims window: review and file claims
    paperwork.py       reads claim PDFs: claim form, till receipt, packing slip
    claims.py          matches a claim to its photos, staff review, filing

    unlock_dialog.py   password screen at launch
    access.py          checks and changes the shop password

    launcher.go        Windows launcher (Go)
    autoglass.ico      app icon
    requirements.txt   pinned Python packages
  tests/               automated tests
  run_tests.py         runs every test
  Staff-Guide.txt      staff guide, shown by the app's Help button
  IT-Setup.txt         shop password setup for IT
  BUILD.txt            build, packaging and acceptance notes
  Run Photo Sorter.bat starts the app from the bundled runtime
  access.ini           this machine's password file location (not in git)
samples/               real customer photos and PDFs for local testing (not in git)
```

## Run it (development)

From the `source` folder, with a Python environment that has `src/requirements.txt` installed:

```
python src/app.py      start the app
python run_tests.py    run all tests
```

The app needs `access.ini` beside `src/`. See `IT-Setup.txt`.
Windows builds are described in `BUILD.txt`.

## Customer files

`samples/` holds real customer photos and claim forms. Keep them out of the
repository and out of anything sent to the client.
