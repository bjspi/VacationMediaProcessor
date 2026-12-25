"""Fixes what must come out for real files from phones and cameras, for every way to process them.

The samples are too large and too private for the repository. They live in ``temp_samples``,
one folder per collection, next to an ``approved.json`` with the approved results. Before a
release::

    python -m tests.acceptance            # compare with the approved results
    python -m tests.acceptance approve    # after a review of latest.md: these must come out from now on

:mod:`tests.acceptance.workflows` lists what is done with the samples,
:mod:`tests.acceptance.facts` what is looked at afterwards.
"""
