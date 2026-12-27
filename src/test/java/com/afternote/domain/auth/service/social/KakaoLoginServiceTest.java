package com.afternote.domain.auth.service.social;

import com.afternote.domain.auth.dto.SocialUserInfo;
import com.afternote.global.exception.CustomException;
import com.afternote.global.exception.ErrorCode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@ExtendWith(OutputCaptureExtension.class)
class KakaoLoginServiceTest {
    @ParameterizedTest
    @ValueSource(strings = {
            "", "\"email\":null,", "\"email\":\"\",",
            "\"email\":\"unsafe@test.com\",\"is_email_valid\":true,\"is_email_verified\":false,",
            "\"email\":\"unsafe@test.com\",\"is_email_valid\":false,\"is_email_verified\":true,",
            "\"email\":\"unsafe@test.com\","})
    void missingOrUnverifiedEmailCannotBeUsedForAccountMatching(String emailFields) {
        SocialUserInfo info = service("{\"id\":123,\"kakao_account\":{" + emailFields
                + "\"profile\":{\"nickname\":\"tester\"}}}").getUserInfo("token");
        assertThat(info.getProviderId()).isEqualTo("123");
        assertThat(info.getEmail()).isNullOrEmpty();
    }

    @Test
    void verifiedEmailIsAvailableForSignupAndLinking() {
        SocialUserInfo info = service("""
                {"id":123,"kakao_account":{"email":"safe@test.com","is_email_valid":true,
                "is_email_verified":true,"profile":{"nickname":"tester"}}}
                """).getUserInfo("token");
        assertThat(info.getEmail()).isEqualTo("safe@test.com");
    }

    @Test
    void missingProviderIdIsRejected() {
        assertThatThrownBy(() -> service("{\"kakao_account\":{}}").getUserInfo("token"))
                .isInstanceOf(CustomException.class)
                .satisfies(ex -> assertThat(((CustomException) ex).getErrorCode())
                        .isEqualTo(ErrorCode.SOCIAL_LOGIN_FAILED));
    }

    @Test
    void upstreamUnauthorizedLogsOnlyStatusAndNumericCode(CapturedOutput output) {
        KakaoLoginService service = service(HttpStatus.UNAUTHORIZED,
                "{\"code\":-401,\"msg\":\"private-kakao-message\"}");

        assertThatThrownBy(() -> service.getUserInfo("input-access-token"))
                .isInstanceOf(CustomException.class)
                .satisfies(ex -> assertThat(((CustomException) ex).getErrorCode())
                        .isEqualTo(ErrorCode.SOCIAL_LOGIN_FAILED));
        assertThat(output.getAll()).contains("kakaoHttpStatus=401, kakaoCode=-401")
                .doesNotContain("private-kakao-message", "input-access-token");
    }

    @ParameterizedTest
    @ValueSource(strings = {"", "invalid JSON", "{\"code\":\"untrusted-code\"}"})
    void unreadableUpstreamErrorKeepsTheLoginError(String body, CapturedOutput output) {
        KakaoLoginService service = service(HttpStatus.UNAUTHORIZED, body);

        assertThatThrownBy(() -> service.getUserInfo("token"))
                .isInstanceOf(CustomException.class)
                .satisfies(ex -> assertThat(((CustomException) ex).getErrorCode())
                        .isEqualTo(ErrorCode.SOCIAL_LOGIN_FAILED));
        assertThat(output.getAll()).contains("kakaoHttpStatus=401, kakaoCode=null")
                .doesNotContain("invalid JSON", "untrusted-code");
    }

    private KakaoLoginService service(String json) {
        return service(HttpStatus.OK, json);
    }

    private KakaoLoginService service(HttpStatus status, String body) {
        WebClient client = WebClient.builder().exchangeFunction(request -> Mono.just(
                ClientResponse.create(status).header("Content-Type", MediaType.APPLICATION_JSON_VALUE)
                        .body(body).build())).build();
        KakaoLoginService service = new KakaoLoginService(client, new ObjectMapper());
        ReflectionTestUtils.setField(service, "kakaoUserInfoUrl", "https://kakao.example/user");
        return service;
    }
}
