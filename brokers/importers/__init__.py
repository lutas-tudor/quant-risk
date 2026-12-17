"""Importatori: documentele brokerului → ``instruments.csv`` + ``profile.toml`` (formatul din ``broker.py``).

* ``xtb_pdf`` — PDF-urile oficiale XTB (specificații, swap-uri, comisioane);
* ``generic_csv`` — orice CSV/Excel, cu maparea coloanelor într-un ``mapping.toml``.

Ambii validează rezultatul cu aceleași reguli ca la încărcare și raportează rândurile pe care nu le-au putut citi.
"""
