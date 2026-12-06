# Code layout

The software provides three calculation methods: chronological travel and charging with a shared private charging capacity per site, chronological travel and charging with individual private charging, and travel and charging by daily activity plans. The example or the external settings identify the method to use.

Each run gets its own workspace with its code, rules and inputs. The command line interface saves the settings and the source and input hashes with the results.

To reproduce a study's results, run these calculations with the study's numerical settings and data. See [Verification](../VERIFICATION.md) for the source checks and for how the execution setup is chosen.

[Code map](CODE_MAP.md) identifies the main scientific and command interface files. [Reproducing the paper results](REPRODUCING_RESULTS.md) explains how an example chooses its source code and settings automatically.
