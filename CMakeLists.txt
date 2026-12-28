cmake_minimum_required(VERSION 3.20)
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/VERSION" TACOSHELL_VERSION LIMIT_COUNT 1)
project(TacoShell VERSION ${TACOSHELL_VERSION} LANGUAGES C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)

add_library(tacoshell_session STATIC src/session.c)
target_include_directories(tacoshell_session PUBLIC include)
add_executable(tacoshell-diagnostic src/diagnostic.c)
target_link_libraries(tacoshell-diagnostic PRIVATE tacoshell_session)
install(TARGETS tacoshell-diagnostic RUNTIME DESTINATION bin)
install(PROGRAMS tools/tacoshell-launch DESTINATION bin)
install(PROGRAMS tools/tacoshell-save DESTINATION bin)
install(FILES LICENSE DESTINATION share/doc/tacoshell)

if(CMAKE_C_COMPILER_ID MATCHES "Clang|GNU")
    target_compile_options(tacoshell_session PRIVATE -Wall -Wextra -Wpedantic -Werror)
    target_compile_options(tacoshell-diagnostic PRIVATE -Wall -Wextra -Wpedantic -Werror)
endif()

include(CTest)
if(BUILD_TESTING)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    add_executable(tacoshell-session-test tests/session.c)
    target_link_libraries(tacoshell-session-test PRIVATE tacoshell_session)
    add_test(NAME session COMMAND tacoshell-session-test)
    add_test(NAME diagnostic COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/diagnostic.py"
        "$<TARGET_FILE:tacoshell-diagnostic>")
    add_test(NAME launcher COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/launcher.py"
        "${CMAKE_CURRENT_SOURCE_DIR}/tools/tacoshell-launch")
    add_test(NAME save COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/save.py"
        "${CMAKE_CURRENT_SOURCE_DIR}/tools/tacoshell-save")
    add_test(NAME retroarch_check COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/retroarch_check.py"
        "${CMAKE_CURRENT_SOURCE_DIR}/tools/retroarch-check")
    add_test(NAME public_tree COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/public_tree.py"
        "${CMAKE_CURRENT_SOURCE_DIR}/tools/check-public-tree.sh")
    add_test(NAME package_contents COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/package_contents.py"
        "${CMAKE_CURRENT_SOURCE_DIR}/CMakeLists.txt"
        "${CMAKE_CURRENT_SOURCE_DIR}/tools/package-contents.txt")
endif()

set(TACOSHELL_LIBRETRO_INCLUDE "" CACHE PATH "Directory containing the libretro.h used for the fixture adapter")
if(TACOSHELL_LIBRETRO_INCLUDE)
    set_property(TARGET tacoshell_session PROPERTY POSITION_INDEPENDENT_CODE ON)
    add_library(tacoshell_libretro SHARED src/retro.c)
    set_target_properties(tacoshell_libretro PROPERTIES PREFIX "")
    target_include_directories(tacoshell_libretro SYSTEM PRIVATE "${TACOSHELL_LIBRETRO_INCLUDE}")
    target_link_libraries(tacoshell_libretro PRIVATE tacoshell_session)
    if(CMAKE_C_COMPILER_ID MATCHES "Clang|GNU")
        target_compile_options(tacoshell_libretro PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    if(BUILD_TESTING)
        add_test(NAME libretro COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/retro.py" "$<TARGET_FILE:tacoshell_libretro>")
    endif()
endif()
