.. _testing:

Testing and CI
==============

How to run tests locally and how GitHub Actions is wired.

Quick start (local)
-------------------

1. **Clone** the repo and install **Python 3.12, 3.13, and 3.14** (see
   ``requires-python`` and tox envs).

2. **Install dev dependencies with uv:**

   .. code-block:: bash

      uv sync --extra test

3. **Lint** (ruff, bandit, format, …):

   .. code-block:: bash

      uv run tox -e lint

4. **Dependency audit:**

   .. code-block:: bash

      uv run tox -e audit

5. **One Python version:**

   .. code-block:: bash

      uv run tox -e py314

   Bare ``uv run pytest`` uses ``pyproject.toml`` addopts and prints **term-missing**
   coverage.

6. **All supported versions + combined coverage (optional):**

   .. code-block:: bash

      uv run tox -e coverage

7. **Parallel matrix (before commit):**

   .. code-block:: bash

      uv run tox run-parallel -p auto -o --skip-env lint

   Runs ``py312``, ``py313``, and ``py314`` concurrently, then ``report`` (depends) to
   combine coverage. Use ``-o`` for live output.

**Subset of tests:** ``uv run tox -e py314 -- tests/v1/test_auth.py -q``

Documentation
-------------

Same gate as CI — run it whenever you change docs:

.. code-block:: bash

   uv run tox -e docs

Requires ``uv sync --extra test`` so ``tox`` is on your PATH. Build fails on Sphinx
warnings (``-W``). See :doc:`contributing` for doc layout, when to edit user-guide pages,
and a direct ``sphinx-build`` workflow for local preview.

Device dumps
------------

Tests check what the cloud sends us and what we send back. They do not imitate the
cloud: whether a device does what we ask is confirmed by people who own one. A few
tests run over every dump in ``tests/v1/device_dumps/``, so a new dump is covered as
soon as it is added. They compare with rules, not with saved results.

``tests/v1/test_dump_updates.py`` goes from one dump to a new dump. It reports the other
values that a function lists, and the lowest and highest of a range, in a poll and as a
Conclave push. The device has to end up equal to one that is found in that state, and
subscribers have to be told. Values that are objects, such as a color or the state of a
security sensor, are only polled, and only if the test knows their fields. The same
goes for the states in dumps that owners took one after another, for example while
arming the alarm or removing a sensor and adding it again. A file in
``tests/v1/data/device_sequences/`` names a dump, and lists for each of those states what
differs from it. To add one, ask the owner for a dump after every change, and run:

.. code-block:: bash

   uv run python scripts/make_sequence.py door-lock --dump door-lock-TBD.json \
       --issue 143 before.json unlocked.json locked.json

``tests/v1/test_dump_writes.py`` uses every control of every device: power, brightness,
color, mode, position, lock, and each number and select. A request has to go to the
right device, with values that the function list of the device allows. If the device
then reports what was sent, it has to equal what the model already shows. A failure
names the control and the states it sent. Arming and disarming need an answer of the
panel, so those are tested with their controller.

``tests/v1/test_odd_values.py`` replaces every state by something the cloud does not
document (null, an unknown text, another type, nothing). No other device may notice. A
device that is known stays, with all its parts. One that is found while a value is odd
has to be there after the next good poll, with everything that was missing.

A test that goes through a dump reports everything that is wrong with it, not only the
first problem.

``tests/v1/test_dump_privacy.py`` checks that no test data tells whose device it is: no
network names, MAC addresses, locations, PINs or email addresses. IDs have to be random
UUIDs, which is what ``anonymize_devices`` makes of them. Text that a device reports
without listing it as a value has to be looked at once, and added to ``KNOWN_TEXT``.
Names that owners gave to devices are not checked, so read those.

Tox environments
----------------

.. list-table::
   :header-rows: 1

   * - Env
     - Purpose
   * - ``lint``
     - pre-commit on all files (includes **bandit** on ``src/``)
   * - ``audit``
     - **pip-audit** on installed runtime dependencies
   * - ``docs``
     - Sphinx HTML build (warnings as errors)
   * - ``default``
     - pytest on current interpreter
   * - ``py312`` / ``py313`` / ``py314``
     - pytest + coverage data in ``.coverage.{envname}``
   * - ``report``
     - ``coverage combine``, terminal report, ``coverage.xml``
   * - ``coverage``
     - Depends on ``report``; convenience meta-env
   * - ``build`` / ``clean`` / ``publish``
     - Packaging (release workflow)

Python versions are defined once in ``[testenv:py3{12,13,14}]``; tox picks the
interpreter from the env name (no per-env ``basepython`` blocks).

Coverage behavior
-----------------

* **Local pytest** — ``addopts = "--cov --cov-report=term-missing"`` in ``pyproject.toml``;
  ``[tool.coverage.run]`` scopes measurement to the ``aioafero`` package (``source_pkgs``)
  and omits ``tests/*``. Do not also pass ``--cov=aioafero`` (duplicates ``source_pkgs`` and
  warns ``module-not-measured``).
* **Tox py envs** — replace addopts with ``--cov --cov-report=`` so each version
  collects silently; ``report`` prints the combined result once.
* **Why replace, not append?** pytest-cov treats ``--cov-report`` as multi-allowed;
  appending ``--cov-report=`` does not cancel ``term-missing`` from config.

GitHub Actions
--------------

Workflows:

* ``.github/workflows/cicd.yaml`` — lint, audit, docs, test matrix (3.12–3.14), combined
  coverage, Codecov (on push/PR/weekly schedule to ``main``).
* ``.github/workflows/codeql-analysis.yml`` — CodeQL static analysis (push/PR/weekly).
* ``.github/workflows/reusable-ci.yaml`` — shared jobs; inputs for Python versions and
  ``run-codecov``.
* ``.github/workflows/release.yaml`` — **Publish** (manual, default branch only): runs
  CI, creates the release tag (bare version, e.g. ``9.5.0``) and GitHub release from
  the ``pyproject.toml`` version, then ``tox -e build`` and PyPI publish. It does not
  touch Read the Docs; see :ref:`hosted-docs`.

CI test step mirrors tox py envs: ``COVERAGE_FILE=.coverage.py312``, pytest with
``-o addopts="--cov --cov-report="``, JUnit XML per version. Coverage artifacts use
``include-hidden-files: true`` because ``.coverage.*`` files are dotfiles excluded by
``upload-artifact`` by default.

Maintenance
-----------

* **Add a Python version** — extend ``[testenv:py3{12,13,14}]`` factor in ``tox.ini``,
  update ``python-versions`` default in ``reusable-ci.yaml``, install the interpreter
  locally, bump classifiers in ``pyproject.toml``.
* **Dependabot** — ``.github/dependabot.yml`` (GitHub Actions, pip, pre-commit); enable
  **Dependabot alerts** and **security updates** in repo settings (see ``SECURITY.md``).

Security scanning
-----------------

See ``SECURITY.md`` in the repository root.

* **Bandit** — Python security lint via pre-commit (``tox -e lint``); config in
  ``pyproject.toml`` ``[tool.bandit]``.
* **pip-audit** — OSV/CVE scan of runtime deps (``tox -e audit``); runs in CI on every
  push/PR and weekly.
* **CodeQL** — GitHub code scanning workflow on push/PR/weekly.
* **Dependabot** — weekly version update PRs plus grouped **security-updates** in
  ``dependabot.yml``.
