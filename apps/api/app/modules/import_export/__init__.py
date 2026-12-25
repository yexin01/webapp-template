"""CSV import and export of the application's rows (CSV-01 to CSV-07): the files of every kind the modules declare
(``app.kernel.row_formats``), written and read through each module's own list and create.

The module reads and writes no table of its own: an export is what the module's list answers the caller, and an import
makes each row with the module's create, all of them or none. No provider, no mode, no migration.
"""
