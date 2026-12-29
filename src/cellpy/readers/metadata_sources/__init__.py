"""Pluggable external metadata sources (#784).

Public surface::

    from cellpy.readers.metadata_sources import (
        MetadataSource, SupportsMetadataPush,   # the Protocols
        MetaQuery, MetaRecord, ExternalLink, FileRef,  # the data shapes
        fetch_meta, push_meta, get_source, register, names,
        MetadataSourceError, MetadataSourceAuthError, UnknownMetadataSource,
        MetadataPushNotSupported,
        local_path, parse_uri_map, URI_MAP_ENV,  # stored URI -> local path
    )

See `cellpy.readers.metadata_sources.contract` for the promises,
`cellpy.readers.metadata_sources.registry` for discovery and the null-object
`fetch_meta`, `cellpy.readers.metadata_sources.uri_map` for the
``CELLPY_URI_MAP`` prefix map, and `cellpy.readers.metadata_sources.testing` for the
conformance kit adapters run.
"""

from cellpy.readers.metadata_sources.contract import (
    FILE_KINDS,
    PROVENANCE_FIELDS,
    ExternalLink,
    FileRef,
    MetadataPushNotSupported,
    MetadataSource,
    MetadataSourceAuthError,
    MetadataSourceError,
    MetaQuery,
    MetaRecord,
    SupportsMetadataPush,
    UnknownMetadataSource,
    validate_record,
)
from cellpy.readers.metadata_sources.registry import (
    ENTRY_POINT_GROUP,
    clear_registry,
    fetch_meta,
    get_registry,
    get_source,
    get_push_source,
    names,
    push_meta,
    register,
)
from cellpy.readers.metadata_sources.uri_map import (
    URI_MAP_ENV,
    configured_uri_map,
    local_path,
    parse_uri_map,
)

__all__ = [
    "ENTRY_POINT_GROUP",
    "FILE_KINDS",
    "PROVENANCE_FIELDS",
    "ExternalLink",
    "FileRef",
    "MetaQuery",
    "MetaRecord",
    "MetadataPushNotSupported",
    "MetadataSource",
    "MetadataSourceAuthError",
    "MetadataSourceError",
    "SupportsMetadataPush",
    "URI_MAP_ENV",
    "UnknownMetadataSource",
    "clear_registry",
    "configured_uri_map",
    "fetch_meta",
    "get_push_source",
    "get_registry",
    "get_source",
    "local_path",
    "names",
    "parse_uri_map",
    "push_meta",
    "register",
    "validate_record",
]
