# Security

## Report a problem privately

Please don't open a public issue for a security problem. Use GitHub's
[private report form](https://github.com/broiisapro/tickcheck/security/advisories/new), which only the
maintainer can read, and say:

- the version of tickcheck, of Python and of your system;
- what you did and what happened, with the smallest data or config that shows it;
- what someone could do with it.

You'll get an answer there. Please give a fix some time before you write about the problem.

## Which versions get fixes

The newest release.

## What to expect of tickcheck

- It reads the data and config files you name, and writes only the reports you ask for. It doesn't
  change your data or connect to the network.
- A config can't run code. A [plugin](https://broiisapro.github.io/tickcheck/guide/plugins/) is a
  Python package, and can: install only those you trust.
- The HTML report shows values from your data as text. A way to make it run a script would be a
  security problem.
