/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Copyright (C) 2016 MediaTek Inc.
 */

#ifndef __ECCCI_INTERNAL_OPTION__
#define __ECCCI_INTERNAL_OPTION__

#define SAP_MEM_ADDR 0x44000000
#define SAP_MEM_SIZE 0x4000000
#define MD_VIEW_BANK4 0x40000000
/* platform info */
#define MD_GENERATION       (6297)
#define MD_PLATFORM_INFO    "6297"
#define AP_PLATFORM_INFO    "MT6880"
#define CCCI_DRIVER_VER     0x20180118

/* @mt6297 {*/
//#define MT6297
#define _97_REORDER_BAT_PAGE_TABLE_
/* @mt6297 }*/

/* buffer management customization */
#define CCCI_MTU            (3584-128)
#define CCCI_NET_MTU        (1500)
#define SKB_POOL_SIZE_4K    (256)
#define SKB_POOL_SIZE_1_5K  (256)
#define SKB_POOL_SIZE_16    (64)
#define BM_POOL_SIZE  \
(SKB_POOL_SIZE_4K+SKB_POOL_SIZE_1_5K+SKB_POOL_SIZE_16)
/*reload pool if pool size dropped below 1/RELOAD_TH */
#define RELOAD_TH           (3)

/* EE dump cunstomization */
#define CCCI_EE_SIZE_CCIF_SRAM (72) /* SRAM size we dump into smem */
/* CCIF dump offset in MD SS debug region */
#define CCCI_EE_OFFSET_CCIF_SRAM (1024 - CCCI_EE_SIZE_CCIF_SRAM)
/* flag to tell WDT is triggered by EPON or not, in MD SS debug region */
#define CCCI_EE_OFFSET_EPON_MD1 (1024*10+68)
/* flag to enable MD power off checking or not, in MD SS debug region */
#define CCCI_EE_OFFSET_EPOF_MD1 (7*1024+0x234)
#define CCCI_EE_SMEM_TOTAL_SIZE (64*1024)
#define CCCI_SMEM_SIZE_RUNTIME_AP (0x800) /* AP runtime data size */
#define CCCI_SMEM_SIZE_RUNTIME_MD (0x800) /* MD runtime data size */
#define CCCI_SMEM_OFFSET_SEQERR (0x34) /* in MD CCCI debug region */
#define CCCI_SMEM_SIZE_DBM (160)
#define CCCI_SMEM_SIZE_DBM_GUARD (8)

#define IPC_L4C_MSG_ID_LEN   (0x40)

/* feature option, always try using platform info first! */
/*#define ENABLE_EMI_PROTECTION*/
#define ENABLE_32K_CLK_LESS

#define CCCI_LOG_LEVEL CCCI_LOG_CRITICAL_UART

#define CONFIG_MTK_CCB
#define M2_SERIAL_PRODUCT

/* @mt6297 {*/
#define HW_CHECK_SUM_ENABLE
#define HW_FRG_FEATURE_ENABLE
#ifdef HW_FRG_FEATURE_ENABLE
/* #define FRG_FEATURE_TEST */
#ifdef FRG_FEATURE_TEST
/* 1024 + 2432 = 3456 */
#define DPMAIF_PKT_SIZE      (128*8) /* == 1024 */
#define DPMAIF_FRG_SIZE      (128*19) /* 2432 */
#else
/* 1664 + 1920 = 3584 (> 3* 1024)+8 */
#define DPMAIF_PKT_SIZE      (128*13) /* == 1664 */
#define DPMAIF_FRG_SIZE      (128*15) /* 1920  */
#endif
#else
#define DPMAIF_PKT_SIZE      (128*28) /* 3584 ==SKB_4K */
#define DPMAIF_FRG_SIZE      (128) /* =_=, no used */
#endif
//#define _HW_REORDER_SW_WORKAROUND_

/*#define CCCI_LOG_LEVEL     1*/
//#define FEATURE_CLK_BUF
//#define DPMAIF_DEBUG_LOG
//#define DEBUG_FOR_CCB
//#define ENABLE_CPU_AFFINITY
#define REFINE_BAT_OFFSET_REMOVE
/* Use dma_alloc_coherent for the hardware-written PIT. A partial
 * cache-line invalidation must not write back neighbouring descriptors. */
/* @mt6297 }*/

/* @mt6298 }*/
#define _DPMAIF_GEN98_CODA_
/* Data packets originate from or are destined for DPMAIF */
#define DATA_PLANE_DPMAIF
#ifdef CONFIG_MTK_TINYSYS_MEDMCU_SUPPORT
#define _DPMAIF_MED_SUPPORT_
#endif
//#ifdef CONFIG_MTK_TINYSYS_SCP_SUPPORT
//#define FEATURE_SCP_CCCI_SUPPORT
//#endif
#define ENABLE_CPU_AFFINITY_WITH_MED
#define IRQ_AFFINITY_WITH_MED (0x02)
#define TASK_AFFINITY_WITH_MED (0x06)
#define CCCI_CPUNUM (4)
/* @mt6298 }*/

/* USIP share memory enable on CPE */
#define USIP_SHARE_MEMORY_FEATURE_ENABLE

#endif
