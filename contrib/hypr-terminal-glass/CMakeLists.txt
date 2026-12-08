cmake_minimum_required(VERSION 3.27)

project(termglass
    DESCRIPTION "MacShell terminal liquid glass: Hyprland window decoration, no decoration:blur"
    VERSION 1.0.0
    LANGUAGES CXX
)

set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

find_package(PkgConfig REQUIRED)
pkg_check_modules(HYPRLAND_DEPS REQUIRED IMPORTED_TARGET
    hyprland
    libdrm
    libinput
    libudev
    lua
    pangocairo
    pixman-1
    wayland-server
    xkbcommon
)

add_library(termglass SHARED src/main.cpp)
set_target_properties(termglass PROPERTIES PREFIX "" OUTPUT_NAME "termglass")
target_compile_options(termglass PRIVATE -Wall -Wextra)
# the plugin must not be pinned in the compositor (otherwise unloading or rebuilding it would not work)
if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
    target_compile_options(termglass PRIVATE -fno-gnu-unique)
endif()
target_link_libraries(termglass PRIVATE PkgConfig::HYPRLAND_DEPS)
