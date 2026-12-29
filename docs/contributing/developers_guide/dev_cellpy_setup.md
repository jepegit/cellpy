# Getting ready to develop

## Get the code

Details of how to get the code can be found in the `contributing` chapter.
If you are reading this, you have probably already done this step.

You also need to work a little bit within the terminal. If you are not familiar with
this, you should try to get some basic knowledge on that before you continue.

And, you will need to have a IDE (integrated development environment) installed.
Good alternatives are
PyCharm (<https://www.jetbrains.com/pycharm/>) and
VSCode (<https://code.visualstudio.com/>).

## Create a development environment

We use [uv](https://docs.astral.sh/uv/). It installs Python and all the packages
in a folder called `.venv` inside the repository, so nothing else on your
computer is changed.

1. [Install uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Run this in the root folder of `cellpy`:

    ```shell
    uv sync --extra batch
    ```

`--extra batch` adds the plotting packages. Without them, the tests that draw
figures are skipped.

`cellpy` is installed in development mode: when you edit the code, the change is
there the next time you import `cellpy`. Put `uv run` in front of a command to run
it in this environment, for example `uv run python` or `uv run cellpy info --check`.

The tests that read Arbin `.res` files need one more program:

- **Linux and macOS:** `mdbtools` (`sudo apt install mdbtools` or
  `brew install mdbtools`). Without it those tests are skipped.
- **Windows:** the Microsoft Access Database Engine driver.

??? note "If you prefer conda"
    The file `environment_dev.yml` in the root folder makes an environment called
    `cellpy_dev_313`:

    ```shell
    conda env create -f environment_dev.yml
    conda activate cellpy_dev_313
    python -m pip install -e .   # the dot is important
    ```

    Then leave out `uv run` in the commands in this guide.

## Check that the tests pass

Still in the root folder of `cellpy`, run:

```shell
uv run pytest
```

Fingers crossed! If the tests pass, you are ready to start developing!
