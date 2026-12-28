/* Copies the glyph ids out of an array of hb_glyph_info_t, which has five 32-bit words with the id first.
   Only a test that looks at the glyph run before every lookup needs this. Without it src/gm.py does the same, slower. */
void ids(const unsigned *infos, unsigned n, unsigned *out) {
  for (unsigned i = 0; i < n; i++) out[i] = infos[5 * i];
}
