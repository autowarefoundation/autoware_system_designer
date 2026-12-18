# Copyright 2026 TIER IV, inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

macro(autoware_system_designer_build_deploy project_name)
  # Supported invocation patterns:
  #   autoware_system_designer_build_deploy(<project> <deployment_name>.deployments)
  #   autoware_system_designer_build_deploy(<project> <design_file>)
  #   autoware_system_designer_build_deploy(<project> <name>.subsystem)
  #   autoware_system_designer_build_deploy(<project> <deployment_or_system_target> PRINT_LEVEL=<LEVEL>)
  #   autoware_system_designer_build_deploy(<project> <deployment_or_system_target> STRICT=<AUTO|ON|OFF>)
  #   autoware_system_designer_build_deploy(<project> <deployment_or_system_target> PRINT_LEVEL=<LEVEL> STRICT=<AUTO|ON|OFF>)
  # PRINT_LEVEL controls what is printed to the terminal (stderr).
  # STRICT controls whether deployment generation failure fails the build.
  #   AUTO: follow AUTOWARE_SYSTEM_DESIGNER_BUILD_DEPLOY_STRICT (default)
  #   ON:   fail build when deployment generation fails
  #   OFF:  warn and continue local build
  # A subsystem target reads <name>.subsystem.yaml under design/ and writes its entry launch file to
  # share/<project>/launch/<name>.launch.xml and its parameter files to share/<project>/exports/<name>/config/.
  # Full logs are still written to the per-target log file.
  # Valid levels: DEBUG, INFO, WARNING, ERROR, CRITICAL.
  set(_EXTRA_ARGS ${ARGN})
  list(LENGTH _EXTRA_ARGS _EXTRA_LEN)
  if(_EXTRA_LEN LESS 1)
    message(FATAL_ERROR "autoware_system_designer_build_deploy: expected at least 1 extra arg (<deployment|design>), got ${_EXTRA_LEN}: ${_EXTRA_ARGS}")
  endif()
  list(GET _EXTRA_ARGS 0 _INPUT_NAME)

  # Defaults
  set(_PRINT_LEVEL "ERROR")
  set(_STRICT_MODE "AUTO")

  # Parse optional args: PRINT_LEVEL=<LEVEL>, STRICT=<AUTO|ON|OFF>
  if(_EXTRA_LEN GREATER 1)
    math(EXPR _LAST_IDX "${_EXTRA_LEN} - 1")
    foreach(_IDX RANGE 1 ${_LAST_IDX})
      list(GET _EXTRA_ARGS ${_IDX} _OPT)
      if(_OPT MATCHES "^PRINT_LEVEL=.+$")
        string(REPLACE "=" ";" _PAIR "${_OPT}")
        list(GET _PAIR 1 _PRINT_LEVEL)
      elseif(_OPT MATCHES "^STRICT=.+$")
        string(REPLACE "=" ";" _PAIR "${_OPT}")
        list(GET _PAIR 1 _STRICT_MODE)
        string(TOUPPER "${_STRICT_MODE}" _STRICT_MODE)
        if(NOT _STRICT_MODE STREQUAL "AUTO" AND NOT _STRICT_MODE STREQUAL "ON" AND NOT _STRICT_MODE STREQUAL "OFF")
          message(FATAL_ERROR "autoware_system_designer_build_deploy: STRICT must be AUTO, ON, or OFF. Got: ${_OPT}")
        endif()
      else()
        message(FATAL_ERROR "autoware_system_designer_build_deploy: supported optional args are PRINT_LEVEL=<LEVEL> and STRICT=<AUTO|ON|OFF>. Got: ${_OPT}")
      endif()
    endforeach()
  endif()

  # Always call find_package so Python3_VERSION_MAJOR/MINOR are guaranteed set,
  # even when the caller already found Python3 before invoking this macro.
  find_package(Python3 REQUIRED COMPONENTS Interpreter)

  # autoware_system_designer_DIR = <prefix>/share/autoware_system_designer/cmake
  get_filename_component(_AWSD_SCRIPT_DIR "${autoware_system_designer_DIR}/../script" ABSOLUTE)
  set(BUILD_PY_SCRIPT "${_AWSD_SCRIPT_DIR}/deployment_process.py")
  set(COLLECT_MANIFESTS_SCRIPT "${_AWSD_SCRIPT_DIR}/collect_system_design_manifests.py")
  set(SYSTEM_DESIGNER_RUNNER_SCRIPT "${_AWSD_SCRIPT_DIR}/system_designer_runner.py")

  # Derive the installed Python package dir from the interpreter version.
  # Glob + lexicographic sort mis-orders versions (e.g. python3.10 sorts before python3.9),
  # so we use Python3_VERSION_MAJOR/MINOR to construct the exact path instead.
  get_filename_component(_AWSD_INSTALL_PREFIX "${autoware_system_designer_DIR}/../../.." ABSOLUTE)
  set(_AWSD_PYVER "${Python3_VERSION_MAJOR}.${Python3_VERSION_MINOR}")
  set(_AWSD_PYTHON_PATH "")
  foreach(_AWSD_SUBDIR
      "local/lib/python${_AWSD_PYVER}/dist-packages"
      "local/lib/python${_AWSD_PYVER}/site-packages"
      "lib/python${_AWSD_PYVER}/dist-packages"
      "lib/python${_AWSD_PYVER}/site-packages"
  )
    if(EXISTS "${_AWSD_INSTALL_PREFIX}/${_AWSD_SUBDIR}")
      set(_AWSD_PYTHON_PATH "${_AWSD_INSTALL_PREFIX}/${_AWSD_SUBDIR}")
      break()
    endif()
  endforeach()
  set(_AWSD_PYTHONPATH_ARGS "")
  if(_AWSD_PYTHON_PATH)
    set(_AWSD_PYTHONPATH_ARGS "PYTHONPATH=${_AWSD_PYTHON_PATH}")
  endif()

  set(OUTPUT_ROOT_DIR "${CMAKE_INSTALL_PREFIX}/share/${CMAKE_PROJECT_NAME}/")
  get_filename_component(WORKSPACE_ROOT "${CMAKE_BINARY_DIR}/../.." ABSOLUTE)

  # Workspace design manifests, collected into this package's build tree on every build so the
  # deployment sees the current set of design files without rebuilding autoware_system_designer.
  set(SYSTEM_DESIGNER_RESOURCE_DIR "${CMAKE_BINARY_DIR}/system_designer_resource")
  # Anchor that manifest paths are written relative to; defaults to the colcon workspace root.
  set(SYSTEM_DESIGN_MANIFEST_ANCHOR "" CACHE PATH
    "Workspace root recorded as the anchor for relative design manifest paths")
  if(SYSTEM_DESIGN_MANIFEST_ANCHOR)
    set(_MANIFEST_ANCHOR "${SYSTEM_DESIGN_MANIFEST_ANCHOR}")
  else()
    set(_MANIFEST_ANCHOR "${WORKSPACE_ROOT}")
  endif()
  # Installed packages outside the scan scope (package, its workspace layer, src) are mapped only on request.
  set(AUTOWARE_SYSTEM_DESIGNER_INCLUDE_INSTALLED_PACKAGES OFF CACHE BOOL
    "Map installed packages outside the system designer scan scope through the ament index")
  set(_COLLECT_EXTRA_ARGS "")
  if(AUTOWARE_SYSTEM_DESIGNER_INCLUDE_INSTALLED_PACKAGES)
    list(APPEND _COLLECT_EXTRA_ARGS --include-installed)
  endif()
  # Packages discovered by colcon, written to the build base by colcon-autoware-system-designer.
  # Without the file, the collector derives its scope from the workspace layout.
  set(AUTOWARE_SYSTEM_DESIGNER_PACKAGE_MAP "" CACHE FILEPATH
    "Package map for the system designer scan; defaults to the one colcon writes to the build base")
  if(AUTOWARE_SYSTEM_DESIGNER_PACKAGE_MAP)
    if(NOT EXISTS "${AUTOWARE_SYSTEM_DESIGNER_PACKAGE_MAP}")
      message(FATAL_ERROR
        "AUTOWARE_SYSTEM_DESIGNER_PACKAGE_MAP does not exist: ${AUTOWARE_SYSTEM_DESIGNER_PACKAGE_MAP}")
    endif()
    set(_PACKAGE_MAP_FILE "${AUTOWARE_SYSTEM_DESIGNER_PACKAGE_MAP}")
  else()
    get_filename_component(_PACKAGE_MAP_FILE
      "${CMAKE_BINARY_DIR}/../.autoware_system_designer_packages.json" ABSOLUTE)
  endif()
  set(LOG_DIR "${WORKSPACE_ROOT}/log/latest_build/${CMAKE_PROJECT_NAME}")
  set(LOG_FILE "${LOG_DIR}/build_${_INPUT_NAME}.log")
  # If OFF (default), deployment failures are reported but do not fail package build.
  # If ON, deployment failures fail package build (recommended for CI).
  if(NOT DEFINED AUTOWARE_SYSTEM_DESIGNER_BUILD_DEPLOY_STRICT)
    set(AUTOWARE_SYSTEM_DESIGNER_BUILD_DEPLOY_STRICT OFF)
  endif()
  string(TOLOWER "${_STRICT_MODE}" _STRICT_MODE_CLI)
  set(_WORKSPACE_ARGS "")
  if(EXISTS "${CMAKE_SOURCE_DIR}/workspace.yaml")
    list(APPEND _WORKSPACE_ARGS "${CMAKE_SOURCE_DIR}/workspace.yaml")
  endif()

  if(_INPUT_NAME MATCHES ".*\\.deployments$")
    # Deployments table name (without .yaml): resolve under this package's deployment directory.
    set(_DEPLOYMENT_FILE "${CMAKE_SOURCE_DIR}/deployment/${_INPUT_NAME}.yaml")
    set(_LOG_DESC "(deployments_table=${_INPUT_NAME})")
  elseif(_INPUT_NAME MATCHES ".*\\.system$")
    # Explicit system entity target.
    set(_DEPLOYMENT_FILE "${_INPUT_NAME}")
    set(_LOG_DESC "(system=${_INPUT_NAME})")
  elseif(_INPUT_NAME MATCHES "^([a-z][a-z0-9_]*)\\.subsystem$")
    # Subsystem: one entity behind the launch file it generates.
    set(_SUBSYSTEM_NAME "${CMAKE_MATCH_1}")
    file(GLOB_RECURSE _SUBSYSTEM_FILES "${CMAKE_SOURCE_DIR}/design/*${_INPUT_NAME}.yaml")
    list(FILTER _SUBSYSTEM_FILES INCLUDE REGEX "/${_SUBSYSTEM_NAME}\\.subsystem\\.yaml$")
    list(LENGTH _SUBSYSTEM_FILES _SUBSYSTEM_FILE_COUNT)
    if(NOT _SUBSYSTEM_FILE_COUNT EQUAL 1)
      message(FATAL_ERROR
        "autoware_system_designer_build_deploy: expected one ${_INPUT_NAME}.yaml under ${CMAKE_SOURCE_DIR}/design, "
        "found ${_SUBSYSTEM_FILE_COUNT}: ${_SUBSYSTEM_FILES}"
      )
    endif()
    list(GET _SUBSYSTEM_FILES 0 _DEPLOYMENT_FILE)
    set(_SUBSYSTEM_OUTPUT "launch/${_SUBSYSTEM_NAME}.launch.xml")
    # A source file or directory at a generated path would be installed over the generated one.
    foreach(_SUBSYSTEM_GENERATED "${_SUBSYSTEM_OUTPUT}" "exports/${_SUBSYSTEM_NAME}")
      if(EXISTS "${CMAKE_SOURCE_DIR}/${_SUBSYSTEM_GENERATED}")
        message(FATAL_ERROR
          "autoware_system_designer_build_deploy: ${_SUBSYSTEM_GENERATED} exists in the package source and would be "
          "installed over the generated subsystem files; remove it."
        )
      endif()
    endforeach()
    set(_LOG_DESC "(subsystem=${_INPUT_NAME}, output=${_SUBSYSTEM_OUTPUT})")
  else()
    message(FATAL_ERROR
      "autoware_system_designer_build_deploy: unsupported target '${_INPUT_NAME}'. "
      "Use '<name>.deployments', '<name>.subsystem' or '*.system'."
    )
  endif()

  # The manifest tree is shared by every deploy target of the package and collected once per build.
  set(_COLLECT_TARGET collect_system_design_manifests_${project_name})
  if(NOT TARGET ${_COLLECT_TARGET})
    add_custom_target(${_COLLECT_TARGET} ALL
      COMMAND ${CMAKE_COMMAND} -E make_directory ${LOG_DIR}
      COMMAND ${CMAKE_COMMAND} -E rm -rf ${SYSTEM_DESIGNER_RESOURCE_DIR}
      COMMAND ${Python3_EXECUTABLE} ${SYSTEM_DESIGNER_RUNNER_SCRIPT} run
        --log-file ${LOG_DIR}/collect_system_design_manifests.log --
        ${Python3_EXECUTABLE} ${COLLECT_MANIFESTS_SCRIPT}
          ${CMAKE_SOURCE_DIR}
          ${SYSTEM_DESIGNER_RESOURCE_DIR}
          ${CMAKE_INSTALL_PREFIX}
          --anchor ${_MANIFEST_ANCHOR}
          --workspace-root ${WORKSPACE_ROOT}
          --package-map-file ${_PACKAGE_MAP_FILE}
          ${_COLLECT_EXTRA_ARGS}
      COMMENT "Collecting system design manifests; full log: ${LOG_DIR}/collect_system_design_manifests.log"
    )
  endif()

  add_custom_target(run_build_py_${_INPUT_NAME} ALL
    COMMAND ${CMAKE_COMMAND} -E env
      ${_AWSD_PYTHONPATH_ARGS}
      AUTOWARE_SYSTEM_DESIGNER_BUILD_DEPLOY_STRICT=${AUTOWARE_SYSTEM_DESIGNER_BUILD_DEPLOY_STRICT}
      ${Python3_EXECUTABLE} ${SYSTEM_DESIGNER_RUNNER_SCRIPT}
        deploy
        --log-file ${LOG_FILE}
        --print-level ${_PRINT_LEVEL}
        --strict ${_STRICT_MODE_CLI}
        --package ${CMAKE_PROJECT_NAME}
        ${BUILD_PY_SCRIPT}
        ${_DEPLOYMENT_FILE}
        ${SYSTEM_DESIGNER_RESOURCE_DIR}
        ${OUTPUT_ROOT_DIR}
        ${_WORKSPACE_ARGS}
    COMMENT "Running build.py script ${_LOG_DESC}. PRINT_LEVEL=${_PRINT_LEVEL}, STRICT=${_STRICT_MODE} (env default=${AUTOWARE_SYSTEM_DESIGNER_BUILD_DEPLOY_STRICT}); full log: ${LOG_FILE}"
  )
  add_dependencies(run_build_py_${_INPUT_NAME} ${_COLLECT_TARGET})
  autoware_system_designer_generated_param_files_target(_GENERATED_PARAM_FILES_TARGET)
  add_dependencies(run_build_py_${_INPUT_NAME} ${_GENERATED_PARAM_FILES_TARGET})
  add_dependencies(${project_name} run_build_py_${_INPUT_NAME})
endmacro()
