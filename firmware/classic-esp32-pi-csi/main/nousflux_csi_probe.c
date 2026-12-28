/*
 * NousFlux classic-ESP32 CSI probe.
 *
 * Original glue firmware using documented ESP-IDF Wi-Fi CSI and ESP-NOW APIs.
 * It intentionally reports measured CSI amplitudes and radio metadata only.
 * It does not estimate a person's range, position, floor, or identity.
 */
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "esp_event.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_now.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "nvs_flash.h"

#define NF_MAGIC 0x4e464353u
#define NF_AMP_BINS 48
#define NF_CSI_BYTES 256

#if CONFIG_NF_ROLE_SENDER
static const uint8_t NODE_B_MAC[ESP_NOW_ETH_ALEN] = {0x4c, 0xc3, 0x82, 0x15, 0x79, 0x5c};
#endif
/* Default peer for the existing two-ESP mode; Pi-AP mode replaces it at join. */
static uint8_t probe_peer_mac[ESP_NOW_ETH_ALEN] = {0x4c, 0xc3, 0x82, 0x28, 0x3a, 0x40};
static uint8_t connected_channel = CONFIG_NF_WIFI_CHANNEL;
#if CONFIG_NF_PI_AP
static uint32_t station_ipv4;
#endif

typedef struct __attribute__((packed)) {
    uint32_t magic;
    uint32_t sequence;
    uint32_t sender_time_us;
} nf_probe_packet_t;

typedef struct {
    uint32_t sequence;
    uint32_t timestamp_us;
    int8_t rssi;
    int8_t noise;
    uint8_t channel;
    uint8_t source_mac[ESP_NOW_ETH_ALEN];
    uint16_t length;
    bool first_word_invalid;
    int8_t raw[NF_CSI_BYTES];
} nf_csi_sample_t;

static QueueHandle_t csi_queue;
static uint8_t local_mac[ESP_NOW_ETH_ALEN];

#if CONFIG_NF_PI_AP
static void wifi_event_handler(void *context, esp_event_base_t base,
                               int32_t event_id, void *event_data)
{
    (void)context;
    if (base == WIFI_EVENT && event_id == WIFI_EVENT_STA_DISCONNECTED) {
        memset(probe_peer_mac, 0, sizeof(probe_peer_mac));
        (void)esp_wifi_connect();
    } else if (base == WIFI_EVENT && event_id == WIFI_EVENT_STA_CONNECTED) {
        wifi_ap_record_t ap = {0};
        if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK) {
            memcpy(probe_peer_mac, ap.bssid, ESP_NOW_ETH_ALEN);
            connected_channel = ap.primary;
        }
    } else if (base == IP_EVENT && event_id == IP_EVENT_STA_GOT_IP) {
        const ip_event_got_ip_t *event = event_data;
        if (event) station_ipv4 = event->ip_info.ip.addr;
    }
}
#endif

static void init_wifi(void)
{
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
#if CONFIG_NF_PI_AP
    esp_netif_t *station_netif = esp_netif_create_default_wifi_sta();
    configASSERT(station_netif);
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID,
                                               wifi_event_handler, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP,
                                               wifi_event_handler, NULL));
#endif
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
#if CONFIG_NF_PI_AP
    wifi_config_t station = {0};
    strncpy((char *)station.sta.ssid, CONFIG_NF_PI_AP_SSID, sizeof(station.sta.ssid) - 1);
    strncpy((char *)station.sta.password, CONFIG_NF_PI_AP_PASSWORD,
            sizeof(station.sta.password) - 1);
    station.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &station));
#endif
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
    ESP_ERROR_CHECK(esp_wifi_set_channel(CONFIG_NF_WIFI_CHANNEL, WIFI_SECOND_CHAN_NONE));
    ESP_ERROR_CHECK(esp_read_mac(local_mac, ESP_MAC_WIFI_STA));
#if CONFIG_NF_PI_AP
    ESP_ERROR_CHECK(esp_wifi_connect());
    wifi_ap_record_t ap = {0};
    esp_netif_ip_info_t ip = {0};
    unsigned waiting_seconds = 0;
    for (;;) {
        if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK &&
            esp_netif_get_ip_info(station_netif, &ip) == ESP_OK && ip.ip.addr != 0) {
            memcpy(probe_peer_mac, ap.bssid, ESP_NOW_ETH_ALEN);
            connected_channel = ap.primary;
            station_ipv4 = ip.ip.addr;
            break;
        }
        if (++waiting_seconds % 5 == 0) {
            printf("META,protocol=nousflux-csi-v1,role=receiver,mode=pi-ap,status=waiting_for_ap\n");
        }
        vTaskDelay(pdMS_TO_TICKS(1000));
    }
#endif
}

static void init_espnow(void)
{
#if CONFIG_NF_PI_AP
    return;
#else
    ESP_ERROR_CHECK(esp_now_init());
#if CONFIG_NF_ROLE_SENDER
    esp_now_peer_info_t peer = {0};
    memcpy(peer.peer_addr, NODE_B_MAC, ESP_NOW_ETH_ALEN);
    peer.channel = CONFIG_NF_WIFI_CHANNEL;
    peer.ifidx = WIFI_IF_STA;
    ESP_ERROR_CHECK(esp_now_add_peer(&peer));
    /* CSI requires OFDM training symbols; ESP-NOW otherwise defaults to 1 Mbps. */
    ESP_ERROR_CHECK(esp_wifi_config_espnow_rate(WIFI_IF_STA, WIFI_PHY_RATE_6M));
#endif
#endif
}

static void csi_callback(void *context, wifi_csi_info_t *info)
{
    (void)context;
    if (!info || !info->buf || memcmp(info->mac, probe_peer_mac, ESP_NOW_ETH_ALEN) != 0) {
        return;
    }
    const uint16_t length = info->len > NF_CSI_BYTES ? NF_CSI_BYTES : info->len;
    const uint16_t offset = info->first_word_invalid && length > 4 ? 4 : 0;
    if ((length - offset) / 2 < NF_AMP_BINS) {
        return;
    }
    nf_csi_sample_t sample = {
        .sequence = info->rx_seq,
        .timestamp_us = info->rx_ctrl.timestamp,
        .rssi = info->rx_ctrl.rssi,
        .noise = info->rx_ctrl.noise_floor,
        .channel = info->rx_ctrl.channel,
        .length = length,
        .first_word_invalid = info->first_word_invalid,
    };
    memcpy(sample.source_mac, info->mac, ESP_NOW_ETH_ALEN);
    memcpy(sample.raw, info->buf, length);
    (void)xQueueSend(csi_queue, &sample, 0);
}

static void init_csi(void)
{
    const wifi_csi_config_t config = {
        .lltf_en = true,
        .htltf_en = true,
        .stbc_htltf2_en = true,
        .ltf_merge_en = true,
        .channel_filter_en = true,
        .manu_scale = false,
        .shift = false,
        .dump_ack_en = false,
    };
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous(true));
    ESP_ERROR_CHECK(esp_wifi_set_csi_config(&config));
    ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(csi_callback, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_csi(true));
}

static void print_mac(const uint8_t mac[ESP_NOW_ETH_ALEN])
{
    printf("%02x%02x%02x%02x%02x%02x", mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
}

static void logger_task(void *argument)
{
    (void)argument;
    nf_csi_sample_t sample;
    for (;;) {
        if (xQueueReceive(csi_queue, &sample, portMAX_DELAY) != pdTRUE) {
            continue;
        }
        const uint16_t offset = sample.first_word_invalid && sample.length > 4 ? 4 : 0;
        const uint16_t pairs = (sample.length - offset) / 2;
        printf("{\"v\":1,\"type\":\"csi\",\"layout\":\"lltf20-bins2-25-v1\",\"rx\":\"");
        print_mac(local_mac);
        printf("\",\"ap\":\"");
        print_mac(sample.source_mac);
        printf("\",\"ch\":%u,\"seq\":%" PRIu32 ",\"us\":%" PRIu32
               ",\"rssi\":%d,\"noise\":%d,\"amp\":[",
               sample.channel, sample.sequence, sample.timestamp_us, sample.rssi, sample.noise);
        for (uint16_t bin = 0; bin < NF_AMP_BINS; ++bin) {
            const uint16_t pair = (uint32_t)bin * pairs / NF_AMP_BINS;
            const int8_t i = sample.raw[offset + pair * 2];
            const int8_t q = sample.raw[offset + pair * 2 + 1];
            const uint16_t amplitude = (uint16_t)(i < 0 ? -i : i) + (uint16_t)(q < 0 ? -q : q);
            printf("%u%s", amplitude > 256 ? 256 : amplitude,
                   bin + 1 == NF_AMP_BINS ? "]}\n" : ",");
        }
    }
}

#if CONFIG_NF_ROLE_SENDER
static void sender_task(void *argument)
{
    (void)argument;
    nf_probe_packet_t probe = {.magic = NF_MAGIC};
    const TickType_t delay = pdMS_TO_TICKS(1000 / CONFIG_NF_CSI_RATE_HZ);
    printf("META,protocol=nousflux-csi-v1,role=sender,channel=%d,mac=", CONFIG_NF_WIFI_CHANNEL);
    print_mac(local_mac);
    printf("\n");
    for (;;) {
        probe.sequence++;
        probe.sender_time_us = (uint32_t)esp_timer_get_time();
        (void)esp_now_send(NODE_B_MAC, (const uint8_t *)&probe, sizeof(probe));
        vTaskDelay(delay > 0 ? delay : 1);
    }
}
#endif

void app_main(void)
{
    esp_err_t nvs = nvs_flash_init();
    if (nvs == ESP_ERR_NVS_NO_FREE_PAGES || nvs == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        nvs = nvs_flash_init();
    }
    ESP_ERROR_CHECK(nvs);
    init_wifi();
    init_espnow();
#if CONFIG_NF_ROLE_SENDER
    xTaskCreate(sender_task, "nf_sender", 4096, NULL, 4, NULL);
#else
    csi_queue = xQueueCreate(24, sizeof(nf_csi_sample_t));
    configASSERT(csi_queue);
    init_csi();
    printf("META,protocol=nousflux-csi-v1,role=receiver,mode=%s,channel=%u,mac=",
#if CONFIG_NF_PI_AP
           "pi-ap", connected_channel);
#else
           "esp-now", connected_channel);
#endif
    print_mac(local_mac);
#if CONFIG_NF_PI_AP
    esp_ip4_addr_t ip = {.addr = station_ipv4};
    printf(",peer=");
    print_mac(probe_peer_mac);
    printf(",ip=" IPSTR, IP2STR(&ip));
#endif
    printf("\n");
    xTaskCreate(logger_task, "nf_csi_log", 6144, NULL, 3, NULL);
#endif
}
