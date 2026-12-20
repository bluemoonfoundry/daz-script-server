# Standalone C++ tests: std only, no Daz SDK or Qt. Can be configured on its
# own (cmake -S tests/cpp -B build-tests) or via the top-level CMakeLists.
cmake_minimum_required(VERSION 3.22)
if(NOT PROJECT_NAME)
	project(DazScriptServerTests CXX)
	set(CMAKE_CXX_STANDARD 17)
	set(CMAKE_CXX_STANDARD_REQUIRED ON)
	enable_testing()
endif()

add_executable(IrayProgressTests
	test_iray_progress.cpp
	${CMAKE_CURRENT_LIST_DIR}/../../src/IrayProgress.cpp)
target_include_directories(IrayProgressTests PRIVATE ${CMAKE_CURRENT_LIST_DIR}/../../include)
add_test(NAME IrayProgressTests COMMAND IrayProgressTests)
