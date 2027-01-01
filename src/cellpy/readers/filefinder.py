# -*- coding: utf-8 -*-

import difflib
import fnmatch
import glob
import logging
import os
import pathlib
import re
import sys
import time
from typing import Optional, Union, List, Tuple
import warnings

import cellpy.exceptions
from cellpy.parameters import prms
from cellpy.internals.connections import OtherPath
import cellpy.config as config

logger = logging.getLogger(__name__)


# TODO: @jepe - add function for dumping the raw-file directory to a file,
#   for example an sqlite db or a json file,
#   and add function for reading and searching in the dumped file

# TODO: @jepe - add function for searching in cloud storage (dropbox, google drive etc)
# TODO: @jepe - add function for searching in database (sqlite, postgresql etc)
# TODO: @jepe - allow for providing a glob pattern also when using file_list by editing the batch.py script

# Warn when auto_use_file_list dumps a huge shared tree (issue #690).
_LARGE_FILE_LIST_WARN = 5000

# ``<date>_<project><number>`` then optional ``_suffix`` / extension (#1075).
_PROJECT_RUN_NAME = re.compile(
    r"^(?P<date>\d+)_(?P<project>.+?)(?P<number>\d+)(?:[_.].*)?$"
)


def parse_project_run_number(
    name: Union[str, os.PathLike],
    project: str,
) -> Optional[int]:
    """Return the run number if *name* matches ``<date>_<project><number>``.

    The date prefix is digits (typically ``YYYYMMDD``). *project* is matched
    case-insensitively and must sit immediately before the number so ``SAL``
    does not match ``SALAMANDER12``. An optional suffix (``_cc``, extension)
    is allowed after the number. Directories are stripped; no I/O.

    Returns:
        The integer run number, or ``None`` if *name* does not match.
    """
    if not project:
        return None
    stem = pathlib.Path(name).name
    match = _PROJECT_RUN_NAME.fullmatch(stem)
    if match is None:
        return None
    if match.group("project").casefold() != project.casefold():
        return None
    return int(match.group("number"))


def find_by_project(
    project: str,
    number_min: int,
    number_max: int,
    *,
    kind: str = "cellpy",
    root: Union[OtherPath, pathlib.Path, str, None] = None,
) -> List[dict]:
    """List cellpy or raw files matching a project token and number range.

    Walks ``config.paths.cellpydatadir`` or ``config.paths.rawdatadir``
    (override with *root*) using `find_in_raw_file_directory`, then
    keeps names that `parse_project_run_number` accepts with *project*
    and whose number lies in ``[number_min, number_max]`` inclusive.

    *kind* ``"cellpy"`` filters to ``config.file_names.cellpy_file_extension``.
    *kind* ``"raw"`` keeps any file the parser accepts. The other configured
    directory is never searched. Zero matches return ``[]``, not an error.

    Returns:
        List of ``{path, name, number, kind}`` dicts, sorted by number then name.
    """
    if kind not in ("cellpy", "raw"):
        raise ValueError(f"kind must be 'cellpy' or 'raw', got {kind!r}")

    if root is None:
        root = (
            config.paths.cellpydatadir
            if kind == "cellpy"
            else config.paths.rawdatadir
        )

    extension = None
    if kind == "cellpy":
        extension = config.file_names.cellpy_file_extension
        if extension and str(extension).startswith("."):
            extension = str(extension)[1:]

    hits: List[dict] = []
    for path in find_in_raw_file_directory(raw_file_dir=root, extension=extension):
        number = parse_project_run_number(path, project)
        if number is None or number < number_min or number > number_max:
            continue
        hits.append(
            {
                "path": path,
                "name": pathlib.Path(path).name,
                "number": number,
                "kind": kind,
            }
        )
    hits.sort(key=lambda item: (item["number"], item["name"]))
    return hits


def _folder_name_key(name: str) -> str:
    """``name`` without what people mix up in folder names: case and separators."""
    return re.sub(r"[\s_.-]+", "", name).casefold()


def similar_folders(folder: Union[OtherPath, pathlib.Path, str], n: int = 3) -> List[str]:
    """Names of up to *n* folders next to *folder* with a similar name (#691).

    Names that differ only in case or separators (space, ``_``, ``-``, ``.``)
    come first, then near misses such as typos. The parent folder is listed
    one level deep, also when it is remote. If it cannot be listed the answer
    is ``[]``: this is for hints in messages about a missing folder, and must
    not hide them.
    """
    folder = OtherPath(folder)
    wanted = _folder_name_key(folder.name)
    similar = []
    try:
        siblings = {}
        for path in folder.parent.listdir():
            siblings.setdefault(_folder_name_key(path.name), []).append(path)
        # An exact match of the keys has the highest similarity, so it is first.
        for key in difflib.get_close_matches(wanted, siblings, n=len(siblings) or 1):
            for path in sorted(siblings[key], key=lambda p: p.name):
                if path.is_dir():
                    similar.append(path.name)
                    if len(similar) == n:
                        return similar
    except Exception as exc:  # noqa: BLE001 - any file system or connection error
        logger.debug(f"could not look for folders similar to {folder.raw_path}: {exc}")
    return similar


def did_you_mean(folder: Union[OtherPath, pathlib.Path, str]) -> str:
    """A sentence (with a leading space) that suggests `similar_folders`, or ``""``."""
    names = [repr(name) for name in similar_folders(folder)]
    if not names:
        return ""
    return f" Did you mean {' or '.join(names)}? The project name must match the folder name exactly."


def find_in_raw_file_directory(
    raw_file_dir: Union[OtherPath, pathlib.Path, str, None] = None,
    project_dir: Union[OtherPath, pathlib.Path, str, None] = None,
    extension: Optional[str] = None,
    glob_txt: Optional[str] = None,
    allow_error_level: Optional[int] = 3,
):
    """Dumps the raw-file directory to a list.

    Args:
        raw_file_dir(path): optional, directory where to look for run-files
            (default: read prm-file)
        project_dir(path): optional, subdirectory in raw_file_dir to look for run-files
        extension (str): optional, extension of run-files (without the '.'). If
            not given, all files will be listed.
        glob_txt (str, optional): optional, glob pattern to use when searching for files.
        allow_error_level (int, optional): accept errors up to this level when using the find command Defaults to 3.
            (1 raises Exception, 2 skips, 3 tries to process the stdout regardless).

    Returns:
        list of str: list of file paths.

    Raises:
        SearchError: the search failed, or ``project_dir`` does not exist, and
            ``allow_error_level`` is 1. Otherwise a missing ``project_dir`` is
            logged as critical, with the names of similar folders.

    Examples:
        >>> # find all files in your raw-file directory:
        >>> filelist_1 = filefinder.find_in_raw_file_directory()

        >>> # find all files in your raw-file directory in the subdirectory 'MY-PROJECT':
        >>> filelist_2 = filefinder.find_in_raw_file_directory(raw_file_dir=rawdatadir/"MY-PROJECT")

        >>> # find all files in your raw-file directory with the extension '.raw' in the subdirectory 'MY-PROJECT':
        >>> filelist_3 = filefinder.find_in_raw_file_directory(raw_file_dir=rawdatadir/"MY-PROJECT", extension="raw")

        >>> # find all files in your raw-file directory with the extension '.raw' in the subdirectory 'MY-PROJECT'
        >>> # that contains the string 'good' in the file name
        >>> filelist_4 = filefinder.find_in_raw_file_directory(
        >>>     raw_file_dir=rawdatadir/"MY-PROJECT",
        >>>     glob_txt="*good*",
        >>>     extension="raw"
        >>>)

    Notes:
        Uses ``OtherPath.rglob(..., files_only=True)`` so remote dumps can use
        listing ``type`` / ``find -L`` without a per-path ``is_file()`` STAT.
    """

    file_list = []

    if raw_file_dir is None:
        raw_file_dir = config.paths.rawdatadir

    # 'dressing' the raw_file_dir in a list in case we want to
    # search in several folders (not implemented yet):
    if not isinstance(raw_file_dir, (list, tuple)):
        raw_file_dir = [OtherPath(raw_file_dir)]
    else:
        raw_file_dir = [OtherPath(d) for d in raw_file_dir]

    if project_dir is not None:
        raw_file_dir = [r / project_dir for r in raw_file_dir]

    if glob_txt is None:
        glob_txt = "*"  # all files

    if extension is not None:
        if extension.startswith("."):
            glob_txt = f"{glob_txt}{extension}"
        else:
            glob_txt = f"{glob_txt}.{extension}"

    logger.info(f"Searching for files matching: {glob_txt}")
    for d in raw_file_dir:
        logger.debug(f"searching in folder: {d}")
        try:
            # files_only: directories matching "*" are excluded without remote is_file STATs.
            matches = list(d.rglob(glob_txt, files_only=True))
        except cellpy.exceptions.OptionalDependencyError:
            raise  # nothing remote can be found before the extra is installed
        except Exception as exc:
            logger.critical(
                f"Errors encounter when searching in {d.raw_path}: {exc}"
            )
            if allow_error_level == 1:
                raise cellpy.exceptions.SearchError(
                    f"Errors encounter when searching in ({d.raw_path}) ->\n{exc}"
                ) from exc
            if allow_error_level == 2:
                logger.critical("Skipping this folder")
                continue
            matches = []

        # Checked only when nothing was found, to save remote calls.
        if project_dir is not None and not matches and not d.is_dir():
            msg = f"The project folder {d.raw_path} does not exist.{did_you_mean(d)}"
            logger.critical(msg)
            if allow_error_level == 1:
                raise cellpy.exceptions.SearchError(msg)

        for match in matches:
            if match.is_external:
                file_list.append(match.full_path)
            else:
                file_list.append(str(match).replace("\\", "/"))
    number_of_files = len(file_list)
    if number_of_files == 0:
        logger.critical(
            "No files found (recursive search returned no regular files; "
            "directories/symlinks alone are not counted)"
        )
    elif number_of_files >= _LARGE_FILE_LIST_WARN:
        logger.warning(
            "Raw-file dump found %s files (>= %s). Walking a huge shared "
            "rawdatadir (e.g. all projects) is slow over SFTP; prefer a "
            "project-scoped rawdatadir, set auto_use_file_list=False, or see "
            "issue #691 for project-scoped search.",
            number_of_files,
            _LARGE_FILE_LIST_WARN,
        )
    logger.info(f"Found {number_of_files} files")
    return file_list


def list_raw_file_directory(
    raw_file_dir: Union[OtherPath, pathlib.Path, str, None] = None,
    project_dir: Union[OtherPath, pathlib.Path, str, None] = None,
    extension: Optional[str] = None,
    levels: Optional[int] = 1,
    only_filename: Optional[bool] = False,
    with_prefix: Optional[bool] = True,
):
    """Dumps the raw-file directory to a list.

    Args:
        raw_file_dir(path): optional, directory where to look for run-files
            (default: read prm-file)
        project_dir(path): optional, subdirectory in raw_file_dir to look for run-files
        extension (str): optional, extension of run-files (without the '.'). If
            not given, all files will be listed.
        levels (int, optional): How many sublevels to list. Defaults to 1.
            If you want to list all sublevels, use `listdir(levels=-1)`.
            If you want to list only the current level (no subdirectories),
            use `listdir(levels=0)`.
        only_filename (bool, optional): If True, only the file names will be
            returned. Defaults to False.
        with_prefix (bool, optional): If True, the full path to the files including
            the prefix and the location (e.g. 'scp://user@server.com/...')
            will be returned. Defaults to True.

    Returns:
        list of str: list of file paths (only the actual file names).

    Notes:
        This function might be rather slow and memory consuming if you have
        a lot of files in your raw-file directory. If you have a lot of files,
        you might want to consider running this function in a separate process
        (e.g. in a separate python script or using multiprocessing).

        The function currently returns the full path to the files from the
        root directory. It does not include the prefix (e.g. ssh://).
        Future versions might change this to either include the prefix or
        return the files relative to the ``raw_file_dir`` directory.
    """

    file_list = []

    if raw_file_dir is None:
        raw_file_dir = config.paths.rawdatadir

    # 'dressing' the raw_file_dir in a list in case we want to
    # search in several folders (not implemented yet):
    if not isinstance(raw_file_dir, (list, tuple)):
        raw_file_dir = [OtherPath(raw_file_dir)]
    else:
        raw_file_dir = [OtherPath(d) for d in raw_file_dir]

    if project_dir is not None:
        raw_file_dir = [r / project_dir for r in raw_file_dir]

    for d in raw_file_dir:
        _file_list = d.listdir(levels=levels)
        if extension is not None:
            logger.debug(f"filtering for extension: {extension}")
            # listdir yields path objects; fnmatch needs strings
            _file_list = [
                f for f in _file_list if fnmatch.fnmatch(str(f), f"*.{extension}")
            ]
        if only_filename:
            logger.debug("only returning the file names")
            _file_list = [f.name for f in _file_list]
        elif with_prefix:
            logger.debug("adding prefix to file names")
            logger.debug(f"{d.pathlike_location=}")
            _file_list = [d.pathlike_location / f for f in _file_list]

        file_list.extend(_file_list)

    return file_list


def search_for_files(
    run_name: str,
    raw_extension: Optional[str] = None,
    cellpy_file_extension: Optional[str] = None,
    raw_file_dir: Union[OtherPath, pathlib.Path, str, None] = None,
    project_dir: Union[OtherPath, pathlib.Path, str, None] = None,
    cellpy_file_dir: Union[OtherPath, pathlib.Path, str, None] = None,
    prm_filename: Union[pathlib.Path, str, None] = None,
    file_name_format: Optional[str] = None,
    reg_exp: Optional[str] = None,
    sub_folders: Optional[bool] = True,
    file_list: Optional[List[str]] = None,
    with_prefix: Optional[bool] = True,
    pre_path: Union[OtherPath, pathlib.Path, str, None] = None,
) -> Tuple[List[str], str]:
    """Searches for files (raw-data files and cellpy-files).


    Args:
        run_name(str): run-file identification.
        raw_extension(str): optional, extension of run-files (without the '.').
        cellpy_file_extension(str): optional, extension for cellpy files
            (without the '.').
        raw_file_dir(path): optional, directory where to look for run-files
            (default: read prm-file)
        project_dir(path): optional, subdirectory in raw_file_dir to look for run-files
        cellpy_file_dir(path): optional, directory where to look for
            cellpy-files (default: read prm-file)
        prm_filename(path): optional parameter file can be given.
        file_name_format(str): format of raw-file names or a glob pattern
            (default: YYYYMMDD_[name]EEE_CC_TT_RR).
        reg_exp(str): use regular expression instead (defaults to None).
        sub_folders (bool): perform search also in sub-folders.
        file_list (list of str): perform the search within a given list
            of filenames instead of searching the folder(s). The list should
            not contain the full filepath (only the actual file names). If
            you want to provide the full path, you will have to modify the
            file_name_format or reg_exp accordingly.
        with_prefix (bool): if True, the file list contains full paths to the
            files (including the prefix and the location).
        pre_path (path or str): path to prepend the list of files selected
             from the file_list.


    Returns:
        run-file names (list of strings) and cellpy-file-name (str of full path).
    """

    # TODO: @jepe - use reg_exp
    # TODO: @jepe - allow for searching in cloud
    # TODO: @jepe - how to implement searching in db?
    # TODO: update prms and conf file to allow for setting if search should be done in
    #  sub-folders, several folders, db, cloud etc
    # TODO: @jepe - find a way to implement automatic file_list creation in a top level func.
    logger.debug(f"searching for {run_name}")
    version = 0.4
    t0 = time.time()

    if reg_exp is None:
        reg_exp = config.file_names.reg_exp

    if raw_extension is None:
        raw_extension = config.file_names.raw_extension

    if raw_extension is None:
        raw_extension = config.file_names.raw_extension

    if cellpy_file_extension is None:
        cellpy_file_extension = config.file_names.cellpy_file_extension

    # backward compatibility check:
    if cellpy_file_extension.startswith("."):
        warnings.warn(
            "Deprecation warning: cellpy_file_extension should not include the '.'"
        )
        cellpy_file_extension = cellpy_file_extension[1:]

    if raw_file_dir is None:
        raw_file_dir = config.paths.rawdatadir

    if file_name_format is None:
        file_name_format = config.file_names.file_name_format

    # 'dressing' the raw_file_dir in a list in case we want to
    # search in several folders (not implemented yet):
    if not isinstance(raw_file_dir, (list, tuple)):
        raw_file_dir = [OtherPath(raw_file_dir)]
    else:
        raw_file_dir = [OtherPath(d) for d in raw_file_dir]

    if project_dir is not None:
        raw_file_dir = [r / project_dir for r in raw_file_dir]

    if reg_exp:
        logger.warning(f"Got reg_exp: {reg_exp}")
        logger.warning("Sorry, but using reg exp is not implemented yet.")

    if prm_filename is not None:
        logger.debug("Sorry, reading prm file is not implemented yet.")

    if cellpy_file_dir is None:
        cellpy_file_dir = OtherPath(config.paths.cellpydatadir)
    else:
        cellpy_file_dir = OtherPath(cellpy_file_dir)

    if file_name_format is None and reg_exp is None:
        try:
            # To be implemented in version 0.5:
            file_name_format = config.file_names.file_name_format
        except AttributeError:
            file_name_format = "YYYYMMDD_[name]EEE_CC_TT_RR"

    if file_name_format.upper() == "YYYYMMDD_[NAME]EEE_CC_TT_RR":
        # backward compatibility check
        if raw_extension.startswith("."):
            warnings.warn(
                "Deprecation warning: raw_extension should not include the '.'"
            )
            raw_extension = raw_extension[1:]
            warnings.warn(f"Removing it -> {raw_extension}")
        # TODO: give warning/error-message if run_name contains more than one file (due to duplicate in db)
        glob_text_raw = f"{run_name}*.{raw_extension}"
    else:
        glob_text_raw = file_name_format

    logger.debug(f"searching for raw files in: {raw_file_dir}")
    logger.debug(f"searching for {run_name}")
    logger.debug(f"using glob {glob_text_raw}")

    cellpy_file = f"{run_name}.{cellpy_file_extension}"
    cellpy_file = cellpy_file_dir / cellpy_file
    # Not sure if for example pandas can handle OtherPath objects:
    cellpy_file = cellpy_file.full_path

    logger.debug(f"generated cellpy filename {cellpy_file}")

    if file_list is not None:
        if len(raw_file_dir) > 1:
            logger.info("you provided several raw file directories")
        logger.debug("searching within provided list of files")

        if with_prefix:
            glob_text_raw_for_list = f"*{glob_text_raw}"
        else:
            glob_text_raw_for_list = glob_text_raw

        run_files = fnmatch.filter(file_list, glob_text_raw_for_list)

        if pre_path is not None:
            pre_path = OtherPath(pre_path)
            run_files = list(map(lambda x: pre_path / x, run_files))

    else:
        run_files = []
        for d in raw_file_dir:
            if d.is_external:
                logger.debug("external file")
            if not d.is_dir():
                hint = did_you_mean(d) if project_dir is not None else ""
                warnings.warn(f"your raw file directory cannot be accessed!{hint}")
                # raise cellpy.exceptions.IOError("your raw file directory cannot be accessed!")
                _run_files = []
            else:
                logger.debug(f"checking in folder {d}")
                logger.debug(f"{sub_folders=}")
                if sub_folders:
                    # files_only lets a remote search use the single find -L
                    # listing instead of walking the tree (#899).
                    _run_files = d.rglob(glob_text_raw, files_only=True)

                else:
                    _run_files = d.glob(glob_text_raw)

                _run_files = [str(_f.resolve()) for _f in _run_files]
                _run_files.sort()
            run_files.extend(_run_files)
    logger.debug(f"run_files: {run_files}")
    return run_files, cellpy_file
