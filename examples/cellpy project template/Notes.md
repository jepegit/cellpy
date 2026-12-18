# How to make a cellpy template

1. Replace NAME in the folder name (e.g. change from cellpy_cookie_NAME to cellpy_cookie_my_great_template).
2. Edit the notebook in the folder, and add more if you want.
3. Create a zip file of the folder (the name of the zip-file should be the same as the folder name, e.g. cellpy_cookie_my_great_template.zip)
4. Copy/move the zip file to the cellpy Templates folder.


# Things to know

1. The `cellpy new` cli command uses 'cookiecutter' for generating the folders and the files from the templates.
2. Variables/parameters you want from the user is defined in the `cookiecutter.json` file.
3. You can then use these variables/parameters inside your notebooks by surrounding them with double curly brackets and pre-pending with `cookiecutter`. For example, if the variable `project_name` is defined in the `cookiecutter.json` file, you can use this inside the notebook(s) by writing `{{cookiecutter.project_name}}`.
4. `cellpy new` fills in `cellpy_version` with the installed version. The `hooks/pre_gen_project.py` script stops if it is older than the template needs (2.2 for this one, since it imports the plot functions from `cellpy.plotting`).
5. The maintained templates live in the [cellpy_cookies](https://github.com/jepegit/cellpy_cookies) repository; look there for more complete examples.