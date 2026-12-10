# Autoglass Photo Sorter

Desktop app for Alpine Glass. It sorts job photos into vehicle folders, checks
ICBC claim paperwork against those photos, and files each finished claim. The
shop password protects the whole app.

## Layout

The code in `source/src` is grouped by feature, and the tests mirror it.

```
source/
  src/
    app.py                 starts the app: password screen, then main window
                           (the Windows launcher runs it as "python -m app")

    sorter/                1. Sort photos into vehicle jobs
      window.py            main window: import, review, export, clear card
      photo_lists.py       photo and job lists (drag and drop)
      job_dialogs.py       start-job and move-to-job dialogs
      review.py            which photos belong to which job
      recognition.py       reads plates and VIN labels from photos (OCR)
      workflow.py          scan a card, verified export, clear card

    claims/                2. Check and file claim paperwork
      window.py            Claims window
      paperwork.py         reads claim PDFs: claim form, till receipt, packing slip
      matching.py          finds the claim's job folder, checks VIN and odometer
      review.py            rows staff check, corrections, choice of job folder
      filing.py            verified copy into "Claim number - Last name"

    security/              3. Shop password
      unlock_dialog.py     password screen at launch
      access.py            checks and changes the password file

    shared/
      interface.py         themes, buttons, progress, help, shared by all windows

    launcher.go            Windows launcher (Go)
    autoglass.ico          app icon
    requirements.txt       pinned Python packages

  tests/                   test_sorter/, test_claims/, test_security/, test_shared/
  run_tests.py             runs every test
  Staff-Guide.txt          staff guide, shown by the app's Help button
  IT-Setup.txt             shop password setup for IT
  BUILD.txt                build, packaging and acceptance notes
  Run Photo Sorter.bat     starts the app from the bundled runtime
  access.ini               this machine's password file location (not in git)
samples/                   real customer photos and PDFs for local testing (not in git)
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
