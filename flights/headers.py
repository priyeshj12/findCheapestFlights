"""Browser headers, captured from Chrome 107 in November 2022 and unchanged since.

The one that changes the answer is `x-goog-ext-259736195-jspb`: it carries language, country and
currency, and without it Google silently quotes US dollars.
"""

HEADERS = {
    "authority": "www.google.com",
    "accept": "*/*",
    "accept-language": "nl-NL,nl;q=0.9,en-US;q=0.8,en;q=0.7",
    "content-type": "application/x-www-form-urlencoded;charset=UTF-8",
    "origin": "https://www.google.com",
    "referer": "https://www.google.com/",
    "sec-ch-ua": '"Google Chrome";v="107", "Chromium";v="107", "Not=A?Brand";v="24"',
    "sec-ch-ua-arch": '"x86"',
    "sec-ch-ua-bitness": '"64"',
    "sec-ch-ua-full-version": '"107.0.5304.88"',
    "sec-ch-ua-full-version-list": '"Google Chrome";v="107.0.5304.88", "Chromium";v="107.0.5304.88", "Not=A?Brand";v="24.0.0.0"',  # noqa: E501
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-model": "",
    "sec-ch-ua-platform": '"Windows"',
    "sec-ch-ua-platform-version": '"15.0.0"',
    "sec-ch-ua-wow64": "?0",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/107.0.0.0 Safari/537.36",  # noqa: E501
    "x-client-data": "CJC2yQEIpbbJAQjBtskBCKmdygEIpI/LAQiUocsBCO27zAEI8LzMAQiv18wBCKTZzAEIyNvMAQjE4cwBCMbhzAEI2OjMAQiz68wBCJrszAEI8u3MAQj+7cwBCJDxzAE=",  # noqa: E501
    "x-goog-batchexecute-bgr": '[";4f-4_7LQAAZURN_vdERfrLcT2yYXIaAmACkAIwj8RmZtY1UdQ1sUrtput0__eI3ZHPNgvCLd5xYtG9CSAzM3vkNpHh8AAAA6TwAAAAF1AQeEBRMHl0ne7FqA3Kud5Qi2JMpgsHhpN8_yqbGubPJ_UeCVsNWo4OZ4zNWxpYp8HSl_plBBY3H7cwM6n-u_AWf6JgG_g1yrKXAFVAi9c1kka_Z2nQvYPDKiCG29DxTCqhnUanF1FEKqNgR5I6EwaJI7pQz9HdEocOVSfWIts3Vpnc5557xQ7Jl0-Lqgv8GQS2CGUBgVyN-4hzpb3-mjxiRf4wbGVARZOpinZxw6lus_-oN1XSUHWUjDGlASAvIWdHksUw4KEmxOvpl0KJf4S70eb5_xhTvMiDlxHqF_R7EyDNthsXmLZD9r2VhcrO0RMzXRhVfSoXAQQ1gJEcy8gpr9hs60K0s-uUQBARXTXNE4zqaS-4oM1MnKc2fqE2sgnPhnB3_Npp0l-tAXBYvcRnM3svUIbASisU814b48Y9Td9Auji-K7szhbcPDB_pMEDbqF4pb_goUoK-F3THlepJd2kFLsZDqwpUly_zKSkcO5e1urC5Jj7svip9Vv-8jrAd6hlhWAGh-q7a7w676i_cWlW7aaXVpsvis8zwUOqDRxRfeRxMMqU47Tzcg8Dkp-c1QI2tzW-3YwOR6BEGGNfSJDIyY5-PFU6PI2EPwaM6O9vlx2Pacp_VecWF1NC29XkdHk5Xw9vbXt5bwxk5LaUCjxJTf7NDAGPkRr2QpV5xhSw1L5Gs822FCeFDL5TukNFzcdLej74hN7Chl6WBucRwadVaYJ17EyvU85R5Qe0HLUnqd5-nXK8i6L9pBaXzOrOvxF7MP-hihotEQb9-O9hvPu8reJznpb-hgszKaLty1iuWU5trmkR_UOqjEXJ_AHpRxKINM6WTmqiOLH0nqh_yfD8EO7b4cg-DqwOWaKA3kte9LeSODjXJRa9U1PswBcZSG5bXLvJSI6JU_xC2gWxTBtySHnndgf-z8RwOvbsewIsq4fnn-MNX0SxEGjLftqFIHIJSjaAfsLKnEg4avn0KPb-GnVbVxMEF9Y9vsWZtnEeQzgjfn8SNznqluE2pjsN_XqeeJkwdPRFbwj14Ro6L23hu96Wt-BMdsHHvHaTcAZdSTpPcnyImQNjf23N2jgjpsFmCJCAylehmE70d3nPcTMMhZoCZkSuFMABJ23hLimXhRR01PdhnDtjVUJbxn2oNhMZMpYE9kmgbUbDhmK1ZyC-GRIzJmTPCTesWqTAPkg9TQekA4cVObEzynAqWpfQNupMV9g2-yz4JHsYfhOJaD5BUt-96xcPocIDIgp5EFWmtCGYRR34v2hZaemRkSNDU9HEK8CXAF8gxHpe7-5tufl6Ok1nAhNYhNUOsrEVmT2kwfirKZ0K1g1vsYoE0h5gkxn02m836e0eckROp8RdWHv1LhGtHwvO7sn-UIdRO_LV3K2uHr7_IV29vQgYoBfNpF3FYeAUlNMQTO_Km3bJUcQZ6mETrFNNx3XfgPILjBsUWupZA00PTNrJtHpCPLklECM2_-YpTI4tGZytaTiZ0ClpuYxklkBauK3hk8v7l38gqjomVq6LrUcmZP3BT0PxGFl5ZKBrkG5HPKau4KrFoDZKCqsHtRF1cL8pgpu3YOOxN8_oNWMoP-DZmxrLpImiJfN7DVVw6GiGewvTt_82JWx5Vz0mRwm3uvpQaHKwofHRre0AHQnfq-He5bRkQ5uy6E6X1bc5BQ7QVmdJB6iyIO3elyR4uoYlix6qHQcTbUfs6s6sUFejrKk2jdeBaMye63FHwfO94Q",null,null,10,null,null,null,0,"4"]',  # noqa: E501
    "x-goog-ext-259736195-jspb": '["nl","NL","EUR",1,null,[-60],null,[[48472236,47907128,48521090,48557171,47984158]],1,[]]',  # noqa: E501
    "x-same-domain": "1",
}
