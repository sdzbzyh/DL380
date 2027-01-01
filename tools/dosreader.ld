OUTPUT_ARCH(i386)
ENTRY(_start)
SECTIONS
{
  . = 0x100;
  .text : { *(.text) }
}
