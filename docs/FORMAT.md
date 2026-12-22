# Wire format v1

All integers are unsigned big-endian. Bits are most significant first. Coordinates
are in the original raster. Downloads may be scaled in either dimension but must
show the full image without cropping, borders or overlays.

* The default raster is 1920×1080, 30 fps. An 8×8 cell carries one bit at Y=32
  or 224 with neutral chroma. Each logical frame is shown twice. The encoder
  writes H.264, CRF 12, limited-range yuv420p.
* Divide each dimension by the cell size, rounding down. Spread the resulting
  grid across the whole image. For N cells reserve 3×512 header bits and at
  least 256 calibration bits. Fit B = floor((N − 1536 − 256) / 2040) whole
  RS blocks. All leftover cells are calibration. The default 240×135 grid
  has 15 blocks (30,600 bits), 1,536 header bits and 264 calibration bits.
* In raster order, select C calibration positions at floor(i N / C), i starting
  at zero. Their values alternate black and white. Among the remaining M cells
  select the 1,536 header positions at floor(i M / 1536). Each third carries
  one complete copy. Fill remaining positions in order with scrambled bits.

## Header

| Offset | Bytes | Meaning |
| --- | ---: | --- |
| 0 | 4 | ASCII SDTV |
| 4 | 1 | Version 1 |
| 5 | 1 | Grid profile ID, the nominal cell size in pixels |
| 6 | 4 | Logical index including parity, zero based |
| 10 | 4 | Total source shards before outer coding |
| 14 | 8 | File length in bytes |
| 22 | 32 | Binary SHA-256 of the original file |
| 54 | 1 each | Data shards K, parity shards R, RS parity bytes, hold |
| 58 | 2 | UTF-8 basename length |
| 60 | 4 | IEEE CRC32 of bytes 0–59 |

The decoder tries individual copies, then bitwise majority. A valid header
identifies each observation. Average adjacent observations of the same index
before deciding payload bits. Sample the centre of each cell and use the
midpoint of the measured black and white means. The input frame rate is irrelevant.
For a nonstandard grid supply the original resolution and cell size on decode.

## Payload and ordering

1. Concatenate the UTF-8 basename and original bytes, then zero pad to a
   multiple of S = B × (255 − RS parity bytes) − 4. The default S is 2,861.
   File and name lengths are carried by every header.
2. Split into groups of K=30 source shards. A group with k actual shards
   uses systematic zfec(k, k+R), R=10 even in the final group. Its logical
   indices are group × (K+R) + shard. With R=0, emit source shards directly in order. Otherwise,
   within windows of eight groups, emit
   shard zero from each, then shard one from each, skipping exhausted groups.
   Each group needs any k distinct valid shards.
3. Append a four-byte IEEE CRC32 over the four-byte index followed by the
   shard. Encode consecutive 191-byte chunks with reedsolo RS(255,191)
   using its standard GF(256) parameters. Each block tolerates up to 32
   damaged bytes. Write byte zero of every block, then byte one, and so on.
4. XOR the interleaved bytes with NumPy PCG64 seeded with the logical index
   (Generator.bytes). On read, undo the XOR and transpose, correct each
   block and verify the frame CRC. Treat rejected frames as erasures.
5. Reconstruct groups in index order, remove name and padding, and verify
   SHA-256 before publishing a new file. Strip directory components and
   never replace an existing destination. Never run recovered content.
