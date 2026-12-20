// SPDX-License-Identifier: GPL-2.0-only
/* The guest has no CCCI device. Answer the one read-only AT query for the
 * test unit using its signed source generation, independently of the OTA. */
#include <stdio.h>
#include <string.h>

int main(int argc,char **argv)
{
    if (argc!=3 || strcmp(argv[1],"--at_cmd") || strcmp(argv[2],"AT+QKENDC"))
        return 1;
    return printf("+QKENDC: %s\r\nOK\r\n",SIM_ENDC)<0;
}
