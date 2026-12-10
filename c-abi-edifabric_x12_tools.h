/* ediFabric Native — C ABI for edifabric-x12-tools (Native AOT shared library).
 *
 * All strings/payloads are UTF-8 (byte* + length) unless noted.
 * Every int-returning function: 0 = success, non-zero = error code.
 * Grow-and-retry: InsufficientCapacity (1) means reallocate to *outLen and call again. For parse, the output that
 * didn't fit is kept for that call (the same input, mode, config and models), which then only copies it: a caller
 * can pass no buffer (NULL, 0) to be told the size, at the cost of one parse. The outputs of up to 16 such calls
 * are kept at once (one for each thread parsing), the oldest dropped past that.
 *
 * Threads: parse, parse_stream, build and the sessions (split_open ... session_close) can be called from several
 * threads at once, for different files: each call has its own reader, and the models (set_map, add_model) and what's
 * made of them are shared, read once. One session is used by one thread at a time. start_split/split, start_merge/merge
 * and get_result are one split and one merge for the process, as before: use the sessions to split or merge files at
 * once. Changing the models (set_map, add_model, remove_model, clear_models) while files are parsed is safe: a parse
 * uses the models as they were when it looked them up. clear_cache forgets the license and closes the sessions: call it
 * when nothing else is running.
 *
 * get_error returns a heap-allocated ANSI C string; free it with free_error.
 */

#pragma once

#ifdef __cplusplus
extern "C" {
#endif

#ifdef _WIN32
#  ifdef EDIFABRIC_X12_EXPORTS
#    define EDIFABRIC_API __declspec(dllexport)
#  else
#    define EDIFABRIC_API __declspec(dllimport)
#  endif
#else
#  define EDIFABRIC_API __attribute__((visibility("default")))
#endif

#include <stdint.h>

/* Lifecycle / logging */
EDIFABRIC_API int  init_logger(const unsigned char* path_utf8, int path_len, int min_level);
EDIFABRIC_API int  shutdown_logger(void);
EDIFABRIC_API int  clear_cache(void);

/* Licensing */
EDIFABRIC_API int  get_app_version(int* app_version);
EDIFABRIC_API int  get_token(const unsigned char* serial, int serial_len,
                             unsigned char* output, int output_capacity, int* output_length);
EDIFABRIC_API int  validate_token(const unsigned char* token, int token_len);
EDIFABRIC_API int  set_token(const unsigned char* token, int token_len);
EDIFABRIC_API int  get_token_expiration(int64_t* expiration_utc);
EDIFABRIC_API int  set_serial(const unsigned char* serial, int serial_len);
EDIFABRIC_API int  ensure_token(const unsigned char* serial, int serial_len, int seconds);

/* Model map (JSON UTF-8) */
EDIFABRIC_API int  set_map(const unsigned char* map, int map_length);

/* Models given by value (Native JSON, UTF-8), as well as or instead of the map. A parse or split looks for its model
 * in the models added first, then in the map.
 * add_model: key as in a map ("850", "850:004010", "837:005010X222A1:sender", ...), or NULL/0 to add it under
 *   {transaction}:{version} and {transaction}:{model} of each of its messages. The model is copied. A key added
 *   already is replaced. 641 (ModelIncorrect) when it isn't a model or has nothing to map it by.
 * remove_model: 642 (ModelNotFound) when no model was added under the key.
 * clear_models: removes the models added; the map stays. clear_cache removes both.
 * count_models: the number of keys models were added under.
 */
EDIFABRIC_API int  add_model(const unsigned char* key, int key_length, const unsigned char* model, int model_length);
EDIFABRIC_API int  remove_model(const unsigned char* key, int key_length);
EDIFABRIC_API int  clear_models(void);
EDIFABRIC_API int  count_models(void);

/* Parse / split / build / merge
 * mode: 1=JSON, 2=JSON+Validate, 3=JSON+Validate+Ack
 * config (JSON, optional for parse): "split", "validate", "ack", and "json": {"typed_numbers": true} for the R and
 *   Nn elements as JSON numbers, an Nn with its decimals implied (16000 in an N2 is 160.00). build takes a number
 *   as it's written: JSON with typed numbers is built back with build_with_models.
 * build_with_models: build by the model of each transaction, got as parse gets it (set_map, add_model) from its
 *   ST and the GS and ISA it's in, or by model (NULL/0 for none) as a map has it. A name of the JSON is a loop,
 *   segment or element of the model, or else a custom property, skipped whatever it's named; an R or Nn number
 *   is made its EDI (an Nn with its decimals implied and leading zeros to its minimum length). 615
 *   (ModelClientNotSet) with no models; a name like a loop, segment or element that isn't in the model, a number
 *   an Nn can't have, or a transaction with no model is 637 (InvalidJson), with the reason in the log.
 *   merge_open_with_models merges so, a segment at a time (see Sessions).
 */
EDIFABRIC_API int  parse(const unsigned char* input, int input_length,
                         int mode,
                         const unsigned char* config, int config_length,
                         unsigned char* output, int output_capacity,
                         int* output_length, int* output_offset);

EDIFABRIC_API int  start_split(const unsigned char* input, int input_length,
                               int mode,
                               const unsigned char* config, int config_length);
EDIFABRIC_API int  split(int* result_size, int* result_offset, unsigned char* last);

EDIFABRIC_API int  build(const unsigned char* input, int input_length,
                         const char* postfix,
                         unsigned char* output, int output_capacity, int* output_length);
EDIFABRIC_API int  build_with_models(const unsigned char* input, int input_length,
                                     const char* postfix,
                                     const unsigned char* model, int model_length,
                                     unsigned char* output, int output_capacity, int* output_length);

EDIFABRIC_API int  start_merge(const unsigned char* input, int input_length);
EDIFABRIC_API int  merge(int* result_size);

EDIFABRIC_API int  get_result(unsigned char* buffer, int buffer_size);

/* Streaming: the output of a parse (the JSON, then the errors from *output_offset when validating) is given to
 * write as it's made, in blocks, with state as given; write returns 0 to go on, otherwise the parse stops with
 * 644 (OutputAborted). Nothing is kept: for large files, written to a file or a response.
 */
typedef int (*edifabric_write_fn)(const unsigned char* data, int length, void* state);
EDIFABRIC_API int  parse_stream(const unsigned char* input, int input_length,
                                int mode,
                                const unsigned char* config, int config_length,
                                edifabric_write_fn write, void* state,
                                int64_t* output_length, int64_t* output_offset);

/* Sessions: splits and merges of their own, as many at once as are opened (start_split/split and
 * start_merge/merge are one of each for the process). Each takes one call at a time. split_next and merge_next
 * are split and merge; their result is got with session_result (as get_result). session_close releases a
 * session; clear_cache closes them all. 643 (SessionNotFound) for a handle closed or never opened.
 * merge_open_with_models is merge_open by the models, as build_with_models: 615 (ModelClientNotSet) with none,
 * and a merge_next that meets a name not in the model or a transaction with no model is 611 (IncorrectInput), as any JSON merge_next can't merge.
 */
EDIFABRIC_API int  split_open(const unsigned char* input, int input_length,
                              int mode,
                              const unsigned char* config, int config_length,
                              int64_t* session);
EDIFABRIC_API int  split_next(int64_t session, int* result_size, int* result_offset, unsigned char* last);
EDIFABRIC_API int  merge_open(const unsigned char* input, int input_length, int64_t* session);
EDIFABRIC_API int  merge_open_with_models(const unsigned char* input, int input_length,
                                          const unsigned char* model, int model_length, int64_t* session);
EDIFABRIC_API int  merge_next(int64_t session, int* result_size);
EDIFABRIC_API int  session_result(int64_t session, unsigned char* buffer, int buffer_size);
EDIFABRIC_API int  session_close(int64_t session);

/* Error messages — free with free_error */
EDIFABRIC_API char* get_error(int error_code);
EDIFABRIC_API void  free_error(char* ptr);

#ifdef __cplusplus
}
#endif
