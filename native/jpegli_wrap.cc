// Thin C ABI over jpegli for ctypes. Deterministic settings are chosen by the caller.
#include <csetjmp>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "jpegli/common.h"
#include "jpegli/encode.h"

#if defined(_WIN32)
#define JW_EXPORT extern "C" __declspec(dllexport)
#else
#define JW_EXPORT extern "C" __attribute__((visibility("default")))
#endif

namespace {
struct ErrorMgr {
  jpeg_error_mgr pub;
  jmp_buf jump;
  char message[JMSG_LENGTH_MAX];
};

void OnError(j_common_ptr cinfo) {
  ErrorMgr* err = reinterpret_cast<ErrorMgr*>(cinfo->err);
  (*cinfo->err->format_message)(cinfo, err->message);
  longjmp(err->jump, 1);
}

void OnMessage(j_common_ptr, int) {}

thread_local char g_last_error[JMSG_LENGTH_MAX] = {0};
}  // namespace

#if defined(_M_X64) || defined(__x86_64__)
#if defined(_MSC_VER)
#include <intrin.h>
static void Cpuid(int leaf, int r[4]) { __cpuidex(r, leaf, 0); }
static unsigned long long Xcr0() { return _xgetbv(0); }
#else
#include <cpuid.h>
static void Cpuid(int leaf, int r[4]) {
  unsigned a, b, c, d;
  __cpuid_count(leaf, 0, a, b, c, d);
  r[0] = a, r[1] = b, r[2] = c, r[3] = d;
}
static unsigned long long Xcr0() {
  unsigned a, d;
  __asm__ volatile("xgetbv" : "=a"(a), "=d"(d) : "c"(0));
  return (static_cast<unsigned long long>(d) << 32) | a;
}
#endif

// 1 when the CPU and OS support every x86-64-v3 feature (AVX2, FMA, BMI1/2, F16C, LZCNT, MOVBE).
JW_EXPORT int jw_cpu_x86_64_v3() {
  int r[4];
  Cpuid(0, r);
  if (r[0] < 7) return 0;
  Cpuid(1, r);
  const unsigned ecx1 = static_cast<unsigned>(r[2]);
  const unsigned need1 = (1u << 0) | (1u << 9) | (1u << 12) | (1u << 13) | (1u << 19) |
                         (1u << 20) | (1u << 22) | (1u << 23) | (1u << 27) | (1u << 28) |
                         (1u << 29);
  if ((ecx1 & need1) != need1) return 0;
  if ((Xcr0() & 6) != 6) return 0;
  Cpuid(7, r);
  const unsigned need7 = (1u << 3) | (1u << 5) | (1u << 8);
  if ((static_cast<unsigned>(r[1]) & need7) != need7) return 0;
  Cpuid(static_cast<int>(0x80000000u), r);
  if (static_cast<unsigned>(r[0]) < 0x80000001u) return 0;
  Cpuid(static_cast<int>(0x80000001u), r);
  const unsigned need_ext = (1u << 0) | (1u << 5);
  return (static_cast<unsigned>(r[2]) & need_ext) == need_ext;
}
#else
JW_EXPORT int jw_cpu_x86_64_v3() { return 0; }
#endif

JW_EXPORT const char* jw_last_error() { return g_last_error; }

JW_EXPORT void jw_free(void* p) { free(p); }

// Returns 0 on success. On success *out/*out_len hold a malloc'd JPEG (free with jw_free).
JW_EXPORT int jw_encode(const void* pixels, int width, int height, size_t stride_bytes,
                        int channels, int bits, float distance, int adaptive_quant,
                        int progressive_level, int chroma_444, const uint8_t* icc,
                        size_t icc_len, unsigned char** out, unsigned long* out_len) {
  if (!pixels || width <= 0 || height <= 0 || (channels != 1 && channels != 3) ||
      (bits != 8 && bits != 16) || !out || !out_len) {
    snprintf(g_last_error, sizeof(g_last_error), "invalid arguments");
    return 1;
  }
  jpeg_compress_struct cinfo;
  ErrorMgr err;
  std::memset(&cinfo, 0, sizeof(cinfo));
  cinfo.err = jpegli_std_error(&err.pub);
  err.pub.error_exit = OnError;
  err.pub.emit_message = OnMessage;
  unsigned char* buffer = nullptr;
  unsigned long size = 0;
  if (setjmp(err.jump)) {
    snprintf(g_last_error, sizeof(g_last_error), "%s", err.message);
    jpegli_destroy_compress(&cinfo);
    free(buffer);
    return 2;
  }
  jpegli_create_compress(&cinfo);
  jpegli_mem_dest(&cinfo, &buffer, &size);
  cinfo.image_width = static_cast<JDIMENSION>(width);
  cinfo.image_height = static_cast<JDIMENSION>(height);
  cinfo.input_components = channels;
  cinfo.in_color_space = channels == 3 ? JCS_RGB : JCS_GRAYSCALE;
  jpegli_set_defaults(&cinfo);
  if (bits == 16) jpegli_set_input_format(&cinfo, JPEGLI_TYPE_UINT16, JPEGLI_NATIVE_ENDIAN);
  jpegli_set_distance(&cinfo, distance, TRUE);
  jpegli_enable_adaptive_quantization(&cinfo, adaptive_quant ? TRUE : FALSE);
  jpegli_set_progressive_level(&cinfo, progressive_level);
  cinfo.optimize_coding = TRUE;
  if (chroma_444) {
    for (int c = 0; c < cinfo.num_components; ++c) {
      cinfo.comp_info[c].h_samp_factor = 1;
      cinfo.comp_info[c].v_samp_factor = 1;
    }
  }
  jpegli_start_compress(&cinfo, TRUE);
  if (icc && icc_len > 0) {
    jpegli_write_icc_profile(&cinfo, icc, static_cast<unsigned int>(icc_len));
  }
  const unsigned char* base = static_cast<const unsigned char*>(pixels);
  JSAMPROW rows[1];
  while (cinfo.next_scanline < cinfo.image_height) {
    rows[0] = const_cast<JSAMPROW>(base + stride_bytes * cinfo.next_scanline);
    jpegli_write_scanlines(&cinfo, rows, 1);
  }
  jpegli_finish_compress(&cinfo);
  jpegli_destroy_compress(&cinfo);
  *out = buffer;
  *out_len = size;
  return 0;
}
