"""Profile de broker (date) și importatori (cod).

Fiecare subdirector cu ``profile.toml`` (și opțional ``instruments.csv``) este un profil citit de ``broker.py``.
``brokers/importers/`` conține convertoarele din documentele brokerilor în acest format. Documentele-sursă (PDF-uri)
stau în ``brokers/<nume>/source/``, care nu intră în repository.
"""
