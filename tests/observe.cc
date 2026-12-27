// Optional research instrument. Use an unmodified 15.2.0 source tree,
// compiled in this translation unit so the callback can READ the budget.
// Never used to accept a browser result or to extend a budget.
#include "harfbuzz.cc"
#include <cstdio>
#include <cstring>
#include <string>
#include <iostream>

static hb_bool_t observe(hb_buffer_t *buf, hb_font_t *, const char *msg, void *) {
  if (!strncmp(msg, "start lookup ", 13) || !strncmp(msg, "end lookup ", 11)) {
    std::printf("%s %d %u %u\n", msg[0] == 's' ? "start" : "end",
                buf->max_ops, buf->len, buf->max_len);
  }
  return true;
}

int main(int argc, char **argv) {
  if (argc != 2 || strcmp(hb_version_string(), "15.2.0")) return 2;
  auto *blob = hb_blob_create_from_file_or_fail(argv[1]);
  if (!blob) return 3;
  auto *face = hb_face_create(blob, 0);
  auto *font = hb_font_create(face);
  hb_ot_font_set_funcs(font);
  std::string text;
  const char *ot[] = {"ot", nullptr};
  while (std::getline(std::cin, text)) {
    if (text.size() > 8192) return 4;
    auto *buf = hb_buffer_create();
    hb_buffer_set_message_func(buf, observe, nullptr, nullptr);
    hb_buffer_add_utf8(buf, text.data(), (int)text.size(), 0, -1);
    hb_buffer_guess_segment_properties(buf);
    bool result = hb_shape_full(font, buf, nullptr, 0, ot);
    unsigned count;
    const auto *info = hb_buffer_get_glyph_infos(buf, &count);
    std::printf("done %d", int(result && hb_buffer_allocation_successful(buf)));
    for (unsigned i = 0; i < count; i++) std::printf(" %u", info[i].codepoint);
    std::puts("");
    hb_buffer_destroy(buf);
  }
  hb_font_destroy(font);
  hb_face_destroy(face);
  hb_blob_destroy(blob);
}
