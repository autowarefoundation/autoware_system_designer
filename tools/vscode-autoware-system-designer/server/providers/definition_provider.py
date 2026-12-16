#!/usr/bin/env python3

from typing import Optional

from lsprotocol import types as lsp
from registry_manager import RegistryManager
from utils.entity_utils import child_entity
from utils.source_map_utils import source_map_line
from utils.text_utils import get_word_at_position
from utils.uri_utils import path_to_uri, uri_to_path

from autoware_system_designer.model.config import Config, ConfigType


class DefinitionProvider:
    """Provides go-to-definition functionality."""

    def __init__(self, registry_manager: RegistryManager):
        self.registry_manager = registry_manager

    def get_definition(self, params: lsp.DefinitionParams, server) -> Optional[lsp.Location]:
        """Handle go-to-definition requests."""
        document = server.workspace.get_document(params.text_document.uri)
        if not document:
            return None

        # Get current word
        line = document.lines[params.position.line]
        word = get_word_at_position(line, params.position.character)

        # Check if it's an entity name
        target = self.registry_manager.get_entity(word)
        if target is not None:
            return self._entity_location(target)

        # Check if it's a connection reference that points to another entity
        current_file_path = uri_to_path(params.text_document.uri)
        current_config = self.registry_manager.get_entity_by_file(current_file_path)

        if current_config:
            location = self._find_definition_in_connection(word, current_config)
            if location:
                return location

        return None

    def _entity_location(self, config: Config) -> lsp.Location:
        """Point at the 'name' field of an entity file."""
        line_num = source_map_line(getattr(config, "source_map", None), "/name") or 0
        return lsp.Location(
            uri=path_to_uri(str(config.file_path)),
            range=lsp.Range(
                start=lsp.Position(line=line_num, character=0),
                end=lsp.Position(line=line_num + 1, character=0),
            ),
        )

    def _find_definition_in_connection(self, word: str, config: Config) -> Optional[lsp.Location]:
        """Find definition for connection references."""
        # Parse the word as a potential connection reference
        parts = word.split(".")

        # Module and system connections: child.direction.port_name
        if len(parts) >= 3 and parts[1] in {"subscriber", "publisher", "server", "client"}:
            entity_name = child_entity(config, parts[0])
            target = self.registry_manager.get_entity(entity_name) if entity_name else None
            if target is not None:
                return self._entity_location(target)

        return None
